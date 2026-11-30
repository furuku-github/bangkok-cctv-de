"""Paths and project-wide constants. Every path comes from an env var (see .env.example)."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

TZ = "Asia/Bangkok"
CRS_STORE = "EPSG:4326"   # storage
CRS_METRIC = "EPSG:32647"  # UTM 47N, metres; use for distances


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "data"))


def images_dir() -> Path:
    return Path(os.environ.get("IMAGES_DIR", str(data_dir() / "raw" / "images")))


def raw_dir() -> Path:
    return data_dir() / "raw"


def reference_dir() -> Path:
    return raw_dir() / "reference"


def silver_dir() -> Path:
    return data_dir() / "silver"


def gold_dir() -> Path:
    return data_dir() / "gold"


def share_dir() -> Path:
    """Local copy of everything published to the team (mirrored to Drive by src/gdrive.py when configured).

    Defaults to $DATA_DIR/share so tests and fresh clones never write into anyone's Drive.
    """
    return Path(os.environ.get("SHARE_DIR") or data_dir() / "share").expanduser()


def scrape_window() -> tuple[date, date]:
    """Inclusive date window for every scraper.

    Defaults to the image window (25-31 Aug 2026) padded by one day each side.
    Override with SCRAPE_START / SCRAPE_END (YYYY-MM-DD).
    """
    start = date.fromisoformat(os.environ.get("SCRAPE_START", "2026-08-24"))
    end = date.fromisoformat(os.environ.get("SCRAPE_END", "2026-09-01"))
    if end < start:
        raise ValueError(f"SCRAPE_END {end} is before SCRAPE_START {start}")
    return start, end


def air_station_max_dist_m() -> float:
    """A camera farther than this from every usable PCD station gets no station (null)."""
    return float(os.environ.get("AIR_STATION_MAX_DIST_M") or 5000)


def traffic_match_radius_m() -> float:
    """BMA junctions farther than this from every camera are dropped (500 m already matches other roads)."""
    return float(os.environ.get("TRAFFIC_MATCH_RADIUS_M") or 200)


def silver_path(name: str) -> Path:
    return silver_dir() / f"{name}.parquet"


def gold_path(name: str) -> Path:
    return gold_dir() / f"{name}.parquet"
