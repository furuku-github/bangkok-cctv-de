"""Publish the lake to the R2 lake bucket: shared layer for teammates + backup of what is on this machine.

    python -m src.lake_r2 [silver|gold|bronze|bronze_images|silver_images|all]

Bucket layout ($R2_LAKE_BUCKET):
    _manifest.json                       rewritten last by every publish
    contracts/<file>                     copies of contracts/ (with silver)
    silver/<table>.parquet               every data/silver/*.parquet, byte for byte
    gold/<table>.parquet                 every data/gold/*.parquet, byte for byte (frontend reads these)
    bronze/<path under data/raw>         data/raw/ without images/, *.zip, *.tmp; write-once
    bronze/images/<camera>/<file name>   every raw image as received (NFC names, rejected ones too); read from the
                                         course zip when it is on disk, else from IMAGES_DIR; write-once
    silver/images/<camera_id>/<image_id>.jpg
                                         clean set for training/serving: only fact_image.is_valid, same bytes as
                                         bronze (server-side copy, nothing uploaded twice); write-once

Contract tables are validated before anything is uploaded. Data files go first and _manifest.json last, so a reader
that sees a new manifest also sees the files it lists. Nothing happens (one log line) when R2 is not configured.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import threading
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from contracts.schemas import CONTRACT_VERSION, validate
from scrapers import course_dataset
from src import config, gold, r2

MANIFEST = "_manifest.json"
CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
CONTRACT_FILES = ["README.md", "fact_detection.md", "gold.md", "CHANGELOG.md", "schemas.py"]
SILVER_TABLES = ["dim_camera", "fact_image"]   # contract tables, validated before upload
GOLD_TABLES = ["dim_camera", "mart_camera_hourly", "mart_district_daily", "mart_incident",
               "mart_traffic_validation"]
BRONZE_SKIP_DIRS = {"images"}
BRONZE_SKIP_SUFFIXES = {".zip", ".tmp"}
LAYERS = ("silver", "gold", "bronze", "bronze_images", "silver_images")


class NotDownloaded(RuntimeError):
    """Local files are iCloud placeholders (content not on disk); reading them can hang, so nothing is uploaded."""


# ---------------------------------------------------------------- which file goes to which key
def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def table_pairs(layer: str, root: Path | None = None) -> list[tuple[Path, str]]:
    root = root or (config.silver_dir() if layer == "silver" else config.gold_dir())
    return [(p, f"{layer}/{p.name}") for p in sorted(root.glob("*.parquet"))]


def contract_pairs() -> list[tuple[Path, str]]:
    return [(CONTRACTS_DIR / f, f"contracts/{f}") for f in CONTRACT_FILES]


def bronze_pairs(raw: Path | None = None) -> list[tuple[Path, str]]:
    raw = raw or config.raw_dir()
    out = []
    for p in sorted(raw.rglob("*")):
        rel = p.relative_to(raw)
        if (not p.is_file() or rel.parts[0] in BRONZE_SKIP_DIRS or p.suffix.lower() in BRONZE_SKIP_SUFFIXES
                or any(part.startswith(".") for part in rel.parts)):
            continue
        out.append((p, "bronze/" + _nfc(rel.as_posix())))
    return out


def silver_image_key(image_id: str) -> str:
    return f"silver/images/{image_id.split('_', 1)[0]}/{image_id}.jpg"


def bronze_image_key(rel: str) -> str:
    """rel = fact_image.path / path under IMAGES_DIR, e.g. 26/26_แยก..._20260826_140042.jpg"""
    return "bronze/images/" + _nfc(rel)


@dataclass(frozen=True)
class ZipMember:
    """One image inside the course zip, read on demand (one ZipFile handle per thread)."""
    zip_path: Path
    name: str
    size: int

    _local = threading.local()

    def read_bytes(self) -> bytes:
        handles = getattr(self._local, "handles", None)
        if handles is None:
            handles = self._local.handles = {}
        zf = handles.get(self.zip_path) or handles.setdefault(self.zip_path, zipfile.ZipFile(self.zip_path))
        return zf.read(self.name)


def course_zip() -> Path | None:
    """The course image zip in bronze, if it is on this disk (not an iCloud placeholder)."""
    z = course_dataset.find_existing(course_dataset.ZIP_NAME)
    return z if z and z.exists() and not not_downloaded([z]) else None


def zip_image_sources(zip_path: Path) -> dict[str, ZipMember]:
    """rel path (<camera>/<file>, NFC, as extracted by cctv_images) -> zip member."""
    out = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            target = course_dataset.member_target(info.filename, Path("."))
            if target is not None:
                out[_nfc(target.as_posix())] = ZipMember(zip_path, info.filename, info.file_size)
    return out


def image_sources(images: Path | None = None, zip_path: Path | None = None) -> dict:
    """rel path -> source of the raw bytes. The course zip when it is on disk (it is what was received, and
    extracted files may be iCloud placeholders), otherwise the files under IMAGES_DIR."""
    zip_path = zip_path or course_zip()
    if zip_path is not None:
        return zip_image_sources(zip_path)
    images = images or config.images_dir()
    return {_nfc(p.relative_to(images).as_posix()): p for p in sorted(images.rglob("*"))
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(images).parts)
            and p.suffix.lower() not in BRONZE_SKIP_SUFFIXES}


def bronze_image_pairs(images: Path | None = None, zip_path: Path | None = None) -> list[tuple]:
    """Every raw image as received (no fact_image needed: bronze does not depend on silver)."""
    return [(src, bronze_image_key(rel)) for rel, src in sorted(image_sources(images, zip_path).items())]


def silver_image_pairs(fact_image: pd.DataFrame, images: Path | None = None,
                       zip_path: Path | None = None) -> tuple[list[tuple], dict]:
    """Valid images only -> (raw source, silver key) and silver key -> bronze key to copy from."""
    sources = image_sources(images, zip_path)
    rows = fact_image.loc[fact_image.is_valid.astype(bool) & fact_image.image_id.notna(), ["image_id", "path"]]
    if rows.image_id.duplicated().any():
        raise ValueError("fact_image has duplicated image_id among valid images")
    missing = [p for p in rows.path if _nfc(p) not in sources]
    if missing:
        raise FileNotFoundError(f"{len(missing)} valid images have no raw file, e.g. {missing[:3]}")
    pairs = [(sources[_nfc(p)], silver_image_key(i)) for i, p in zip(rows.image_id, rows.path)]
    copy_from = {silver_image_key(i): bronze_image_key(p) for i, p in zip(rows.image_id, rows.path)}
    return pairs, copy_from


def not_downloaded(paths) -> list[Path]:
    """Files whose content iCloud moved off this disk (macOS SF_DATALESS flag)."""
    flag = getattr(stat, "SF_DATALESS", 0x40000000)
    return [p for p in paths if getattr(os.stat(p), "st_flags", 0) & flag]


def _require_local(pairs: list[tuple]) -> None:
    off = not_downloaded({p if isinstance(p, Path) else p.zip_path for p, _ in pairs})
    if off:
        raise NotDownloaded(f"{len(off)} files are iCloud placeholders, e.g. {[str(p) for p in off[:3]]}; "
                            "download them first (Finder: Keep Downloaded)")


# ---------------------------------------------------------------- manifest
def detection_model_version() -> str | None:
    """model_version gold was built from (same rule as gold_marts)."""
    path = config.silver_path("fact_detection")
    if not path.exists():
        path = config.silver_path("fact_detection_fake")
    if not path.exists():
        return None
    versions = sorted(pd.read_parquet(path, columns=["model_version"]).model_version.unique())
    want = gold.model_version()
    return want if want in versions else ", ".join(versions)


def _file_info(pairs: list[tuple[Path, str]], md5s: dict[str, str] | None = None) -> dict:
    out = {}
    for path, key in pairs:
        info = {"bytes": path.stat().st_size, "md5": (md5s or {}).get(key) or r2.md5_of(path)}
        if path.suffix == ".parquet":
            info["rows"] = pq.read_metadata(path).num_rows
        out[key] = info
    return out


def write_manifest(layer: str, info: dict, s3=None) -> dict:
    """Merge one layer into the remote manifest and upload it (always the last upload of a publish)."""
    raw = r2.get_bytes(MANIFEST, s3=s3)
    manifest = json.loads(raw) if raw else {}
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    manifest.update(contract_version=CONTRACT_VERSION, updated_at=now)
    manifest.setdefault("layers", {})[layer] = {**info, "published_at": now}
    if layer == "gold":
        manifest["detection_model_version"] = info.get("detection_model_version")
    body = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True, default=str).encode()
    r2.put_bytes(body, MANIFEST, "application/json", s3)
    return manifest


# ---------------------------------------------------------------- publish
def _skip() -> dict:
    reason = r2.skip_reason()
    print(reason, file=sys.stderr)
    return {"skipped": reason}


def publish_silver(s3=None) -> dict:
    if not (s3 or r2.enabled()):
        return _skip()
    pairs = contract_pairs() + table_pairs("silver")
    _require_local(pairs)  # before any read: reading an iCloud placeholder can hang
    for name in SILVER_TABLES:  # contract tables must pass before anything leaves the machine
        validate(name, pd.read_parquet(config.silver_path(name)))
    rep = r2.sync(pairs, s3=s3 or r2.client(), remote=None)
    write_manifest("silver", {"files": _file_info(pairs)}, s3)
    return {**rep.as_meta(), "files": len(pairs)}


def publish_gold(s3=None) -> dict:
    if not (s3 or r2.enabled()):
        return _skip()
    pairs = table_pairs("gold")
    det = [config.silver_path(n) for n in ("fact_detection", "fact_detection_fake")]
    _require_local(pairs + [(p, "") for p in det if p.exists()])
    for name in GOLD_TABLES:
        validate(name, pd.read_parquet(config.gold_path(name)))
    rep = r2.sync(pairs, s3=s3 or r2.client())
    version = detection_model_version()
    write_manifest("gold", {"files": _file_info(pairs), "detection_model_version": version}, s3)
    return {**rep.as_meta(), "files": len(pairs), "detection_model_version": version}


def publish_bronze(s3=None) -> dict:
    if not (s3 or r2.enabled()):
        return _skip()
    pairs = bronze_pairs()
    _require_local(pairs)
    rep = r2.sync(pairs, immutable=True, s3=s3 or r2.client())
    write_manifest("bronze", {"files": len(pairs), "bytes": sum(p.stat().st_size for p, _ in pairs)}, s3)
    return {**rep.as_meta(), "files": len(pairs)}


def publish_bronze_images(s3=None) -> dict:
    if not (s3 or r2.enabled()):
        return _skip()
    pairs = bronze_image_pairs()
    _require_local(pairs)
    rep = r2.sync(pairs, immutable=True, workers=32, s3=s3 or r2.client())
    write_manifest("bronze_images", {"files": len(pairs), "bytes": sum(r2.size_of(p) for p, _ in pairs),
                                     "key_pattern": "bronze/images/<camera folder>/<original file name, NFC>"}, s3)
    return {**rep.as_meta(), "files": len(pairs)}


def _fact_image() -> pd.DataFrame:
    _require_local([(config.silver_path("fact_image"), "")])
    return pd.read_parquet(config.silver_path("fact_image"), columns=["image_id", "path", "is_valid"])


def publish_silver_images(s3=None) -> dict:
    """Valid images copied inside R2 from bronze/images (uploaded only when the bronze copy is missing)."""
    if not (s3 or r2.enabled()):
        return _skip()
    s3 = s3 or r2.client()
    pairs, copy_from = silver_image_pairs(_fact_image())
    _require_local(pairs)
    remote = {**r2.list_keys("bronze/images/", s3=s3), **r2.list_keys("silver/images/", s3=s3)}
    rep = r2.sync(pairs, immutable=True, workers=32, s3=s3, remote=remote, copy_from=copy_from)
    write_manifest("silver_images", {"files": len(pairs), "bytes": sum(r2.size_of(p) for p, _ in pairs),
                                     "key_pattern": "silver/images/{camera_id}/{image_id}.jpg",
                                     "selection": "fact_image.is_valid"}, s3)
    return {**rep.as_meta(), "files": len(pairs)}


PUBLISH = {"silver": publish_silver, "gold": publish_gold, "bronze": publish_bronze,
           "bronze_images": publish_bronze_images, "silver_images": publish_silver_images}


def expected_pairs(layer: str) -> list[tuple[Path, str]]:
    """Local files a layer must have on R2 (used by the asset checks)."""
    if layer == "silver":
        return contract_pairs() + table_pairs("silver")
    if layer == "gold":
        return table_pairs("gold")
    if layer == "bronze":
        return bronze_pairs()
    if layer == "bronze_images":
        return bronze_image_pairs()
    return silver_image_pairs(_fact_image())[0]


if __name__ == "__main__":
    wanted = sys.argv[1:] or ["all"]
    for layer in (LAYERS if wanted == ["all"] else wanted):
        print(layer, PUBLISH[layer]())
