"""Silver `fact_image`: one row per image file with parsed time, quality stats and a reject reason.

    python -m src.image_metadata [--workers N]
Reads  $IMAGES_DIR/**.jpg and $DATA_DIR/silver/dim_camera.parquet
Writes $DATA_DIR/silver/fact_image.parquet and fact_image.profile.txt
"""
from __future__ import annotations

import argparse
import os
import unicodedata
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
from PIL import Image

from src import config
from src.io import write_parquet

IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
BLANK_STD = 6.0           # grayscale std below this = blank / no signal
MIN_WIDTH, MIN_HEIGHT = 160, 120
NIGHT_START_H, NIGHT_END_H = 19, 6   # is_night_clock: 19:00-05:59
STATS_MAX_SIDE = 320      # downscale before computing brightness/contrast (speed)

# Ordered by priority: first matching reason wins.
REJECT_REASONS = ["unparseable_name", "unknown_camera", "corrupt", "blank", "too_small", "duplicate"]

COLUMNS = [
    "image_id", "camera_id", "captured_at", "capture_date", "capture_hour", "is_night_clock", "gap_min",
    "is_valid", "reject_reason", "brightness", "contrast", "width", "height", "file_bytes", "dhash",
    "file_name", "path",
]


@dataclass(frozen=True)
class ParsedName:
    camera_id: int
    captured_at: pd.Timestamp  # tz-aware Asia/Bangkok


def parse_filename(name: str) -> ParsedName | None:
    """`{camera_id}_{location}_{detail}_{YYYYMMDD}_{HHMMSS}.jpg` -> camera_id + time.
    Only the first and last two tokens are trusted; the middle may contain '_' or be NFD."""
    stem = unicodedata.normalize("NFC", Path(name).stem)
    parts = stem.split("_")
    if len(parts) < 3 or not parts[0].isdigit():
        return None
    d, t = parts[-2], parts[-1]
    if not (len(d) == 8 and d.isdigit() and len(t) == 6 and t.isdigit()):
        return None
    try:
        ts = pd.Timestamp(f"{d[:4]}-{d[4:6]}-{d[6:]} {t[:2]}:{t[2:4]}:{t[4:]}").tz_localize(config.TZ)
    except ValueError:
        return None
    return ParsedName(int(parts[0]), ts)


def make_image_id(camera_id: int, ts: pd.Timestamp) -> str:
    return f"{camera_id}_{ts.strftime('%Y%m%d%H%M%S')}"


def dhash(gray: Image.Image, size: int = 8) -> str:
    small = np.asarray(gray.resize((size + 1, size), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):0{size * size // 4}x}"


def image_stats(path: str) -> dict:
    """Pure per-file stats. Never raises: unreadable files return corrupt=True."""
    out = {"corrupt": False, "brightness": np.nan, "contrast": np.nan, "width": pd.NA, "height": pd.NA,
           "dhash": None}
    try:
        with Image.open(path) as im:
            im.load()
            out["width"], out["height"] = im.size
            gray = im.convert("L")
        dh = dhash(gray)
        gray.thumbnail((STATS_MAX_SIDE, STATS_MAX_SIDE))
        arr = np.asarray(gray, dtype=np.float32)
        out.update(brightness=float(arr.mean()), contrast=float(arr.std()), dhash=dh)
    except Exception:  # noqa: BLE001 - any decode failure means the file is corrupt
        out["corrupt"] = True
    return out


def list_images(images_dir: Path) -> list[Path]:
    return sorted(p for p in images_dir.rglob("*")
                  if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."))


def _stats_many(paths: list[str], workers: int) -> list[dict]:
    if workers <= 1 or len(paths) < 200:
        return [image_stats(p) for p in paths]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(image_stats, paths, chunksize=256))


def build_fact_image(files: Iterable[Path], images_dir: Path, known_cameras: set[int],
                     workers: int = 1) -> pd.DataFrame:
    files = list(files)
    rows = []
    for f in files:
        parsed = parse_filename(f.name)
        rows.append({
            "file_name": unicodedata.normalize("NFC", f.name),
            "path": unicodedata.normalize("NFC", f.relative_to(images_dir).as_posix()),
            "file_bytes": f.stat().st_size,
            "camera_id": parsed.camera_id if parsed else pd.NA,
            "captured_at": parsed.captured_at if parsed else pd.NaT,
        })
    df = pd.DataFrame(rows, columns=["file_name", "path", "file_bytes", "camera_id", "captured_at"])
    df["camera_id"] = df["camera_id"].astype("Int64")
    df["captured_at"] = pd.to_datetime(df["captured_at"]).dt.tz_convert(config.TZ) \
        if len(df) else pd.Series(dtype=f"datetime64[ns, {config.TZ}]")

    stats = pd.DataFrame(_stats_many([str(f) for f in files], workers), index=df.index)
    df = pd.concat([df, stats], axis=1)
    df["width"] = df["width"].astype("Int64")
    df["height"] = df["height"].astype("Int64")

    df = df.sort_values(["camera_id", "captured_at", "file_name"], na_position="last").reset_index(drop=True)
    df["reject_reason"] = base_reject_reason(df, known_cameras)

    # duplicate = same dhash as the previous still-valid frame of the same camera
    ok = df["reject_reason"].isna()
    prev = df.loc[ok].groupby("camera_id")["dhash"].shift(1)
    dup_idx = prev.index[(df.loc[ok, "dhash"] == prev).fillna(False)]
    df.loc[dup_idx, "reject_reason"] = "duplicate"

    has_ts = df["captured_at"].notna()
    df["image_id"] = pd.Series(pd.NA, index=df.index, dtype="string")
    df.loc[has_ts, "image_id"] = [make_image_id(int(c), t)
                                  for c, t in zip(df.loc[has_ts, "camera_id"], df.loc[has_ts, "captured_at"])]
    df["capture_hour"] = df["captured_at"].dt.floor("h")
    df["capture_date"] = df["captured_at"].dt.date
    hour = df["captured_at"].dt.hour
    df["is_night_clock"] = ((hour >= NIGHT_START_H) | (hour < NIGHT_END_H)).where(has_ts).astype("boolean")
    df["gap_min"] = df.loc[has_ts].groupby("camera_id")["captured_at"].diff().dt.total_seconds() / 60
    df["is_valid"] = df["reject_reason"].isna()
    df["reject_reason"] = df["reject_reason"].astype("string")
    return df[COLUMNS]


def base_reject_reason(df: pd.DataFrame, known_cameras: set[int]) -> pd.Series:
    """Every reason except `duplicate` (which needs frame order), first match wins."""
    unparseable = df["captured_at"].isna()
    unknown = ~unparseable & ~df["camera_id"].isin(known_cameras)
    corrupt = df["corrupt"].astype(bool)
    blank = ~corrupt & (df["contrast"] < BLANK_STD)
    small = ~corrupt & ((df["width"] < MIN_WIDTH) | (df["height"] < MIN_HEIGHT)).fillna(False).astype(bool)
    reason = pd.Series(pd.NA, index=df.index, dtype="string")
    for name, mask in [("unparseable_name", unparseable), ("unknown_camera", unknown), ("corrupt", corrupt),
                       ("blank", blank), ("too_small", small)]:
        reason = reason.mask(reason.isna() & mask, name)
    return reason


def profile(df: pd.DataFrame) -> str:
    """Human-readable report (date range, gaps, rejects, brightness by hour)."""
    ts = df["captured_at"].dropna()
    valid = df[df["is_valid"]]
    lines = [
        f"images: {len(df):,} | cameras: {df['camera_id'].nunique()} | valid: {len(valid):,} "
        f"({len(valid) / max(len(df), 1):.1%})",
        f"date range: {ts.min()} -> {ts.max()}" if len(ts) else "date range: n/a",
        f"median gap (min): {df['gap_min'].median():.1f} | p95 gap: {df['gap_min'].quantile(.95):.1f}",
        "",
        "reject_reason:",
        df["reject_reason"].fillna("(valid)").value_counts().to_string(),
        "",
        "images per day:",
        ts.dt.date.value_counts().sort_index().to_string(),
        "",
        "mean brightness by clock hour (valid images) - day should be brighter than night if TZ is right:",
        valid.groupby(valid["captured_at"].dt.hour)["brightness"].agg(["count", "mean"]).round(1).to_string(),
    ]
    return "\n".join(lines) + "\n"


def run(images_dir: Path | None = None, dim_camera: Path | None = None, out: Path | None = None,
        workers: int | None = None) -> pd.DataFrame:
    images_dir = images_dir or config.images_dir()
    if not images_dir.is_dir():
        raise FileNotFoundError(f"IMAGES_DIR not found: {images_dir}")
    cams = pd.read_parquet(dim_camera or config.silver_path("dim_camera"), columns=["camera_id"])
    df = build_fact_image(list_images(images_dir), images_dir, set(cams.camera_id.astype(int)),
                          workers=workers if workers is not None else (os.cpu_count() or 1))
    out = out or config.silver_path("fact_image")
    write_parquet(df, out)
    out.with_suffix(".profile.txt").write_text(profile(df), encoding="utf-8")
    return df


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=None)
    d = run(workers=ap.parse_args().workers)
    print(profile(d))
