"""Silver `air_hourly`, `air_station`, `camera_air_station` from bronze PCD JSON.

    python -m src.air

Time convention: PCD's `t` is Thai wall-clock time without a zone and marks the START of the hour (the site's
form labels row 00:00 as "00:00 - 01:00"). So `time` joins capture_hour directly, unlike Open-Meteo rain.
Every negative reading (sentinel -9999 included) becomes null, temperature too: Bangkok never goes below 0.

camera_air_station is kept out of dim_camera on purpose: dim_camera is a strict shared contract, and
core_silver must not depend on the PCD website. PM2.5 and rain are matched separately because only a few
stations have a working rain gauge.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from scrapers import pcd_air
from src import config
from src.dim_camera import load_bkk_features
from src.geo import AdminIndex, pairwise_dist_m
from src.io import write_parquet

_RENAME = {"pm25": "pm25", "pm10": "pm10", "no2": "no2", "co": "co", "o3": "o3", "so2": "so2",
           "temp": "temp_c", "rh": "rh_pct", "bp": "pressure_mmhg", "rain": "rain_mm"}
VALUES = list(_RENAME.values())
HOURLY_COLUMNS = ["station_code", "time", *VALUES]
STATION_COLUMNS = ["station_code", "serial", "name_th", "lat", "lon", "khet_th", "n_hours_with_pm25",
                   "n_hours_with_rain"]
MIN_COVERAGE = 0.5   # a station serves cameras only if it has >= 50% of the window's hours


def window_hours(start: date, end: date) -> int:
    return ((end - start).days + 1) * 24


# ---------------------------------------------------------------- air_hourly
def parse_history(payload: dict) -> pd.DataFrame:
    """One station's history -> HOURLY_COLUMNS. No rows -> empty frame; absent parameters -> null."""
    raw = pd.DataFrame(payload.get("rows") or [], columns=["t", *_RENAME])
    out = pd.DataFrame({"station_code": payload["station"]["name_en"] if len(raw) else [],
                        "time": pd.to_datetime(raw["t"]).dt.tz_localize(config.TZ)})
    for src, dst in _RENAME.items():
        v = pd.to_numeric(raw[src], errors="coerce").astype("float64")
        out[dst] = v.where(v >= 0)
    return out[HOURLY_COLUMNS]


def build_air_hourly(payloads: list[dict], start: date, end: date) -> pd.DataFrame:
    frames = [f for f in map(parse_history, payloads) if len(f)]
    if not frames:
        raise ValueError("no PCD station returned any hourly row")
    df = pd.concat(frames, ignore_index=True)
    lo = pd.Timestamp(start, tz=config.TZ)
    hi = pd.Timestamp(end, tz=config.TZ) + pd.Timedelta(days=1)
    df = df[(df.time >= lo) & (df.time < hi)].drop_duplicates(["station_code", "time"])
    return df.sort_values(["station_code", "time"]).reset_index(drop=True)


# ---------------------------------------------------------------- air_station
def build_air_station(stations: list[dict], air_hourly: pd.DataFrame, admin: AdminIndex) -> pd.DataFrame:
    """One row per Bangkok station. Coordinates outside every Bangkok polygon are wrong -> lat/lon/khet null."""
    count = air_hourly.groupby("station_code")[["pm25", "rain_mm"]].count()
    rows = []
    for s in stations:
        lat, lon, khet, code = s.get("lat"), s.get("lng"), None, s["name_en"]
        if lat is not None and lon is not None:
            props, match, _ = admin.locate(float(lat), float(lon))
            khet = props["amp_th"] if match == "within" else None
        if khet is None:
            lat = lon = None
        n = count.loc[code] if code in count.index else {"pm25": 0, "rain_mm": 0}
        rows.append((code, int(s["serial"]), s["name_th"].strip(), lat, lon, khet, int(n["pm25"]),
                     int(n["rain_mm"])))
    df = pd.DataFrame(rows, columns=STATION_COLUMNS)
    return df.astype({"lat": "float64", "lon": "float64"}).sort_values("station_code").reset_index(drop=True)


# ---------------------------------------------------------------- camera_air_station
def _nearest(dim_camera: pd.DataFrame, stations: pd.DataFrame, max_m: float) -> tuple[list, np.ndarray]:
    if stations.empty:
        return [None] * len(dim_camera), np.full(len(dim_camera), np.nan)
    d = pairwise_dist_m(dim_camera.latitude, dim_camera.longitude, stations.lat, stations.lon)
    k, dist = d.argmin(axis=1), d.min(axis=1)
    codes = stations.station_code.to_numpy()[k]
    return [c if m <= max_m else None for c, m in zip(codes, dist)], np.where(dist <= max_m, dist, np.nan)


def build_camera_air_station(dim_camera: pd.DataFrame, air_station: pd.DataFrame, n_hours: int,
                             max_m: float) -> pd.DataFrame:
    """One row per camera: nearest usable PM2.5 station and nearest usable rain gauge (null beyond max_m)."""
    located, need = air_station.dropna(subset=["lat", "lon"]), MIN_COVERAGE * n_hours
    out = pd.DataFrame({"camera_id": dim_camera.camera_id.to_numpy()})
    for kind, col in (("air", "n_hours_with_pm25"), ("rain", "n_hours_with_rain")):
        codes, dist = _nearest(dim_camera, located[located[col] >= need], max_m)
        out[f"nearest_{kind}_station_code"] = pd.Series(codes, dtype=object)
        out[f"{kind}_station_dist_m"] = dist
    return out.sort_values("camera_id").reset_index(drop=True)


# ---------------------------------------------------------------- comparison with Open-Meteo
def rain_vs_open_meteo(air_hourly: pd.DataFrame, air_station: pd.DataFrame, weather: pd.DataFrame) -> dict:
    """Hourly Pearson r between gauge rain and the nearest Open-Meteo cell, pooled over located stations.

    r_by_shift_h[k]: gauge hour starting H against the Open-Meteo label H+k. k=1 is the same clock hour by both
    documented conventions; the neighbours are there to show sensitivity to the hour label."""
    st = air_station.dropna(subset=["lat", "lon"])
    a = air_hourly[air_hourly.rain_mm.notna() & air_hourly.station_code.isin(st.station_code)]
    if a.empty:
        return {"n_hours": 0, "stations": [], "r_by_shift_h": {}}
    grid = weather[["grid_lat", "grid_lon"]].drop_duplicates().reset_index(drop=True)
    near = grid.iloc[pairwise_dist_m(st.lat, st.lon, grid.grid_lat, grid.grid_lon).argmin(axis=1)]
    a = a.merge(near.reset_index(drop=True).assign(station_code=st.station_code.to_numpy()), on="station_code")
    om = weather.set_index(["grid_lat", "grid_lon", "time"]).precipitation_mm
    r = {}
    for k in (0, 1, 2):
        key = pd.MultiIndex.from_arrays([a.grid_lat, a.grid_lon, a.time + pd.Timedelta(hours=k)])
        v = a.rain_mm.corr(pd.Series(om.reindex(key).to_numpy(dtype=float), index=a.index))
        r[str(k)] = round(float(v), 3) if pd.notna(v) else None
    return {"n_hours": len(a), "stations": sorted(a.station_code.unique().tolist()), "r_by_shift_h": r}


# ---------------------------------------------------------------- run
def _bronze(root: Path | None = None) -> tuple[Path, list[dict], date, date]:
    part = pcd_air.latest_complete(root)
    if part is None:
        raise FileNotFoundError("no complete PCD fetch; run `python -m scrapers.pcd_air`")
    win = json.loads((part / pcd_air.MANIFEST).read_text(encoding="utf-8"))["window"]
    start, end = config.scrape_window()
    if win != {"start": start.isoformat(), "end": end.isoformat()}:
        raise ValueError(f"{part} covers {win}, not the scrape window {start}..{end}; re-run scrapers.pcd_air")
    stations = pcd_air.bangkok_stations(json.loads((part / "stations.json").read_text(encoding="utf-8")))
    return part, stations, start, end


def run_hourly(root: Path | None = None) -> pd.DataFrame:
    part, stations, start, end = _bronze(root)
    payloads = []
    for s in stations:
        p = json.loads((part / f"station_{s['name_en']}.json").read_text(encoding="utf-8"))
        if p.get("rows") and p["station"]["serial"] != s["serial"]:
            raise ValueError(f"{s['name_en']}: file holds serial {p['station']['serial']}, not {s['serial']}")
        payloads.append(p)
    df = build_air_hourly(payloads, start, end)
    write_parquet(df, config.silver_path("air_hourly"))
    return df


def run_station(root: Path | None = None) -> pd.DataFrame:
    _, stations, _, _ = _bronze(root)
    geo = json.loads((config.reference_dir() / "subdistricts.geojson").read_text(encoding="utf-8"))
    hourly = pd.read_parquet(config.silver_path("air_hourly"))
    df = build_air_station(stations, hourly, AdminIndex(load_bkk_features(geo)))
    write_parquet(df, config.silver_path("air_station"))
    return df


def run_camera_station() -> pd.DataFrame:
    df = build_camera_air_station(pd.read_parquet(config.silver_path("dim_camera")),
                                  pd.read_parquet(config.silver_path("air_station")),
                                  window_hours(*config.scrape_window()), config.air_station_max_dist_m())
    write_parquet(df, config.silver_path("camera_air_station"))
    return df


if __name__ == "__main__":
    h, s, c = run_hourly(), run_station(), run_camera_station()
    print(f"air_hourly {len(h):,} rows | {len(s)} stations ({(s.n_hours_with_pm25 > 0).sum()} with pm25) | "
          f"cameras matched: pm25 {c.nearest_air_station_code.notna().sum()}/{len(c)}, "
          f"rain {c.nearest_rain_station_code.notna().sum()}/{len(c)}")
