"""Read side of the image API (api/app.py): pure lookups over silver, gold and the lake bucket on R2.

Data comes from local files under $DATA_DIR, reloaded when a file changes:
    silver/fact_image.parquet           every image, with its status (valid / blank / frozen)
    silver/fact_detection_box.parquet   boxes of one model run (src/detection_box.py); may cover part of the images
    gold/*.parquet                      served as files, listed by gold_manifest()
Image bytes are not served here when R2 is configured: the browser loads them from the lake bucket with a
presigned URL (or R2_PUBLIC_BASE_URL when the bucket has a public domain).

API image ids are `{camera_id}_{YYYYMMDD}_{HHMMSS}`; silver uses `{camera_id}_{YYYYmmddHHMMSS}`. Both are accepted.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from src import config, r2
from src.detection_box import CLASSES
from src.lake_r2 import bronze_image_key, silver_image_key

log = logging.getLogger(__name__)
API_SCHEMA_VERSION = 1
STATUS = {None: "valid", "blank": "blank", "duplicate": "frozen"}  # other reject reasons do not occur in the data
URL_TTL_S = 6 * 3600   # longer than the JSON cache (1 h), so a cached response never holds an expired URL
_ID = re.compile(r"^(\d+)_(\d{8})_?(\d{6})$")


class NotFound(LookupError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- ids
def to_silver_id(image_id: str) -> str | None:
    m = _ID.match(image_id or "")
    return f"{m[1]}_{m[2]}{m[3]}" if m else None


def to_api_id(silver_id: str) -> str:
    cam, ts = silver_id.split("_", 1)
    return f"{cam}_{ts[:8]}_{ts[8:]}"


# ---------------------------------------------------------------- settings
def model_version() -> str | None:
    """Model whose boxes are served when silver holds several: DETECTION_MODEL_VERSION, else the one gold uses."""
    return ((os.environ.get("DETECTION_MODEL_VERSION") or os.environ.get("GOLD_MODEL_VERSION") or "").strip()
            or None)


def public_base_url() -> str | None:
    return (os.environ.get("R2_PUBLIC_BASE_URL") or "").strip().rstrip("/") or None


def iso(ts) -> str:
    return pd.Timestamp(ts).tz_convert(config.TZ).isoformat()


# ---------------------------------------------------------------- data (reloaded when a file changes)
@dataclass
class Snapshot:
    images: pd.DataFrame          # index image_id (silver); camera_id, captured_at, capture_hour, status, ...
    boxes: dict                   # image_id -> list of detection dicts (sorted by confidence desc)
    processed: set                # image ids the model ran on (boxes or not)
    model_version: str | None
    cameras: set


def _mtime(p: Path) -> float:
    return p.stat().st_mtime if p.exists() else 0.0


def load_images(path: Path) -> pd.DataFrame:
    cols = ["image_id", "camera_id", "captured_at", "capture_hour", "is_valid", "reject_reason",
            "width", "height", "path"]
    df = pd.read_parquet(path, columns=cols).dropna(subset=["image_id"])
    reason = df.reject_reason.astype(object).where(df.reject_reason.notna(), None)
    df["status"] = [STATUS.get(r, "blank") for r in reason]
    df["camera_id"] = df.camera_id.astype(int)
    return df.set_index("image_id").sort_values("captured_at")


def load_boxes(path: Path, want: str | None = None) -> tuple[dict, set, str | None]:
    if not path.exists():
        return {}, set(), None
    df = pd.read_parquet(path)
    versions = sorted(df.model_version.dropna().unique())
    if not versions:
        return {}, set(), None
    if want is None and len(versions) > 1:
        raise ValueError(f"fact_detection_box has {versions}; set DETECTION_MODEL_VERSION to choose one")
    want = want or versions[0]
    if want not in versions:
        raise ValueError(f"DETECTION_MODEL_VERSION={want!r} not in {versions}")
    df = df[df.model_version == want]
    processed = set(df.image_id)
    real = df[df.box_idx.notna()].sort_values(["image_id", "score"], ascending=[True, False])
    boxes: dict[str, list] = {}
    for iid, cls, score, x1, y1, x2, y2 in zip(real.image_id, real["class"], real.score, real.x1, real.y1,
                                               real.x2, real.y2):
        boxes.setdefault(iid, []).append({
            "class": cls, "confidence": round(float(score), 4),
            "bbox": {"x1": round(float(x1), 1), "y1": round(float(y1), 1),
                     "x2": round(float(x2), 1), "y2": round(float(y2), 1)}})
    return boxes, processed, want


class Store:
    """Thread-safe holder of the current Snapshot; checks file mtimes at most every few seconds."""

    def __init__(self, check_every_s: float = 5.0):
        self._lock = threading.Lock()
        self._snap: Snapshot | None = None
        self._stamp: tuple | None = None
        self._checked = 0.0
        self.check_every_s = check_every_s

    def _paths(self) -> tuple[Path, Path]:
        return config.silver_path("fact_image"), config.silver_path("fact_detection_box")

    def _load(self) -> Snapshot:
        img, box = self._paths()
        images = load_images(img)
        boxes, processed, version = load_boxes(box, model_version())
        return Snapshot(images, boxes, processed, version, set(images.camera_id.unique()))

    def get(self) -> Snapshot:
        """Current snapshot. Only one thread reloads; the others keep answering from the old snapshot meanwhile.
        A failed reload is logged and the old snapshot stays in use (retried at the next check)."""
        snap = self._snap
        now = time.monotonic()
        if snap is not None and now - self._checked < self.check_every_s:
            return snap
        if not self._lock.acquire(blocking=snap is None):
            return snap                                   # another thread is reloading
        try:
            self._checked = now
            img, box = self._paths()
            stamp = (_mtime(img), _mtime(box), model_version())
            if self._snap is None or stamp != self._stamp:
                try:
                    new = self._load()
                except Exception:
                    if self._snap is None:
                        raise                             # nothing to fall back to
                    log.exception("reload failed; still serving the previous data")
                else:
                    self._snap, self._stamp = new, stamp
            return self._snap
        finally:
            self._lock.release()


# ---------------------------------------------------------------- responses
def list_images(snap: Snapshot, camera_id: int, day: date, hour: int) -> dict:
    if camera_id not in snap.cameras:
        raise NotFound("camera_not_found", f"No camera {camera_id}")
    start = pd.Timestamp(datetime(day.year, day.month, day.day, hour), tz=config.TZ)
    img = snap.images
    rows = img[(img.camera_id == camera_id) & (img.capture_hour == start)]
    return {"camera_id": camera_id, "date": day.isoformat(), "hour": hour,
            "images": [{"image_id": to_api_id(i), "captured_at": iso(r.captured_at), "status": status(snap, i, r)}
                       for i, r in rows.iterrows()]}


def status(snap: Snapshot, silver_id: str, row) -> str:
    if row.status != "valid":
        return row.status
    return "valid" if silver_id in snap.processed else "not_processed"


def image_url(silver_id: str, row, s3=None) -> tuple[str, str | None]:
    """(url, expires_at). Valid images live under silver/images, rejected ones only under bronze/images."""
    key = silver_image_key(silver_id) if row.status == "valid" else bronze_image_key(row.path)
    base = public_base_url()
    if base:
        from urllib.parse import quote
        return f"{base}/{quote(key)}", None
    if r2.enabled():
        s3 = s3 or r2.client()
        url = s3.generate_presigned_url("get_object", Params={"Bucket": r2.lake_bucket(), "Key": key},
                                        ExpiresIn=URL_TTL_S)
        expires = pd.Timestamp.now(tz=config.TZ).floor("s") + pd.Timedelta(seconds=URL_TTL_S)
        return url, expires.isoformat()
    return f"/api/v1/images/{to_api_id(silver_id)}/jpeg", None   # local fallback, served by the API itself


def get_image(snap: Snapshot, image_id: str, s3=None) -> dict:
    sid = to_silver_id(image_id)
    if sid is None or sid not in snap.images.index:
        raise NotFound("image_not_found", f"No image {image_id}")
    row = snap.images.loc[sid]
    st = status(snap, sid, row)
    dets = snap.boxes.get(sid, []) if st == "valid" else []
    counts = {c: 0 for c in CLASSES}
    for d in dets:
        counts[d["class"]] += 1
    url, expires = image_url(sid, row, s3)
    return {
        "image_id": to_api_id(sid), "camera_id": int(row.camera_id), "captured_at": iso(row.captured_at),
        "status": st,
        "image": {"url": url, "expires_at": expires,
                  "width": None if pd.isna(row.width) else int(row.width),
                  "height": None if pd.isna(row.height) else int(row.height), "content_type": "image/jpeg"},
        "model": model_info(snap) if st == "valid" else None,
        "detections": dets, "counts": counts}


def model_info(snap: Snapshot) -> dict:
    """Only what the delivery states. Thresholds are not in the files the model repo writes (null until they are)."""
    v = snap.model_version or ""
    name, _, version = v.partition("@")
    return {"name": name or None, "version": v or None, "conf_threshold": None, "nms_iou_threshold": None,
            "class_agnostic_nms": None, "inferred_at": None}


def etag(snap: Snapshot, image_id: str) -> str:
    return '"' + hashlib.sha1(f"{image_id}|{snap.model_version}|{len(snap.processed)}".encode()).hexdigest()[:16] + '"'


def local_image_path(snap: Snapshot, image_id: str) -> Path:
    sid = to_silver_id(image_id)
    if sid is None or sid not in snap.images.index:
        raise NotFound("image_not_found", f"No image {image_id}")
    return config.images_dir() / snap.images.loc[sid].path


# ---------------------------------------------------------------- gold
def gold_files() -> list[Path]:
    return sorted(config.gold_dir().glob("*.parquet"))


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_gold_cache: dict[tuple, dict] = {}


def gold_manifest(base_url: str) -> dict:
    """Current gold snapshot. version = time of the newest gold file, so it changes whenever a table changes."""
    import pyarrow.parquet as pq

    files = gold_files()
    stamp = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    if stamp not in _gold_cache:
        newest = max((p.stat().st_mtime for p in files), default=0)
        tables = [{"name": p.stem, "url": f"/api/v1/gold/files/{p.name}", "rows": pq.read_metadata(p).num_rows,
                   "bytes": p.stat().st_size, "sha256": _sha256(p)} for p in files]
        _gold_cache.clear()
        _gold_cache[stamp] = {"version": pd.Timestamp(newest, unit="s", tz=config.TZ).floor("s").isoformat(),
                              "schema_version": API_SCHEMA_VERSION, "tables": tables}
    out = _gold_cache[stamp]
    return {**out, "tables": [{**t, "url": base_url.rstrip("/") + t["url"]} for t in out["tables"]]}


def gold_file(name: str) -> Path:
    p = config.gold_dir() / name
    if not re.fullmatch(r"[a-z0-9_]+\.parquet", name) or not p.is_file():
        raise NotFound("table_not_found", f"No gold table {name}")
    return p
