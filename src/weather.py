"""Silver `weather_hourly` from bronze Open-Meteo JSON.

    python -m src.weather
One row per (grid cell, hour). Several sites can fall in the same model grid cell -> deduplicated.
Open-Meteo labels hour T with the total for (T-1h, T]; the shift to image hour buckets happens in Gold.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src import config
from src.io import write_parquet

COLUMNS = ["grid_lat", "grid_lon", "time", "precipitation_mm", "temperature_c", "wind_speed_kmh",
           "wind_direction_deg"]
_RENAME = {"precipitation": "precipitation_mm", "temperature_2m": "temperature_c",
           "wind_speed_10m": "wind_speed_kmh", "wind_direction_10m": "wind_direction_deg"}


def parse_day(payload: dict) -> pd.DataFrame:
    frames = []
    for loc in payload["locations"]:
        h = pd.DataFrame(loc["hourly"]).rename(columns=_RENAME)
        h["grid_lat"], h["grid_lon"] = float(loc["latitude"]), float(loc["longitude"])
        frames.append(h)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["time", *_RENAME.values()])


def build_weather_hourly(files: list[Path]) -> pd.DataFrame:
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat([parse_day(json.loads(f.read_text(encoding="utf-8"))) for f in files], ignore_index=True)
    # Open-Meteo returns local wall-clock strings because we pass timezone=Asia/Bangkok.
    df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(config.TZ)
    for c in ("precipitation_mm", "temperature_c", "wind_speed_kmh", "wind_direction_deg"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.drop_duplicates(["grid_lat", "grid_lon", "time"])
    return df[COLUMNS].sort_values(["grid_lat", "grid_lon", "time"]).reset_index(drop=True)


def run(root: Path | None = None, out: Path | None = None) -> pd.DataFrame:
    root = root or config.raw_dir() / "open_meteo"
    df = build_weather_hourly(sorted(root.glob("dt=*/sites.json")))
    write_parquet(df, out or config.silver_path("weather_hourly"))
    return df


if __name__ == "__main__":
    d = run()
    print(f"{len(d):,} rows | {d[['grid_lat', 'grid_lon']].drop_duplicates().shape[0]} grid cells | "
          f"{d.time.min()} -> {d.time.max()}")
