"""Open-Meteo historical archive -> bronze, one JSON per day.

    python -m scrapers.open_meteo [--start YYYY-MM-DD --end YYYY-MM-DD]
Writes $DATA_DIR/raw/open_meteo/dt=YYYY-MM-DD/sites.json
Request points = one per site_id (cameras <= 50 m apart share a site) from silver dim_camera.
Note: reanalysis/model data, not rain-gauge readings.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from scrapers.http import Throttle, session
from src import config
from src.io import write_json_once

URL = "https://archive-api.open-meteo.com/v1/archive"
HOURLY = "precipitation,temperature_2m,wind_speed_10m,wind_direction_10m"


def bronze_root() -> Path:
    return config.raw_dir() / "open_meteo"


def site_points(dim_camera: pd.DataFrame) -> pd.DataFrame:
    return (dim_camera.groupby("site_id", as_index=False)[["latitude", "longitude"]].mean()
            .sort_values("site_id").reset_index(drop=True))


def fetch_day(points: pd.DataFrame, day: date, sess=None) -> dict:
    sess = sess or session()
    params = {
        "latitude": ",".join(f"{v:.5f}" for v in points.latitude),
        "longitude": ",".join(f"{v:.5f}" for v in points.longitude),
        "start_date": day.isoformat(), "end_date": day.isoformat(),
        "hourly": HOURLY, "timezone": config.TZ,
    }
    r = sess.get(URL, params=params, timeout=90)
    r.raise_for_status()
    locs = r.json()
    locs = locs if isinstance(locs, list) else [locs]
    # API answers in request order; keep the site_id next to each answer for traceability.
    return {"request": {**params, "site_id": points.site_id.tolist()}, "locations": locs}


def scrape(day: date, dim_camera: pd.DataFrame, root: Path | None = None) -> Path:
    path = (root or bronze_root()) / f"dt={day.isoformat()}" / "sites.json"
    if not path.exists():
        write_json_once(path, fetch_day(site_points(dim_camera), day))
    return path


def scrape_range(start: date, end: date, dim_camera: pd.DataFrame, delay: float = 1.0) -> list[Path]:
    t, out, d = Throttle(delay), [], start
    while d <= end:
        t.wait()
        out.append(scrape(d, dim_camera))
        d += timedelta(days=1)
    return out


if __name__ == "__main__":
    s0, e0 = config.scrape_window()
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=date.fromisoformat, default=s0)
    ap.add_argument("--end", type=date.fromisoformat, default=e0)
    a = ap.parse_args()
    cams = pd.read_parquet(config.silver_path("dim_camera"))
    for p in scrape_range(a.start, a.end, cams):
        print(p)
