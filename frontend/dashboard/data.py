"""Gold data loading (channel 1 in api_spec.md at the repo root).

Two sources, picked with GOLD_SOURCE:
  api   - GET /api/v1/gold/manifest, then download each table (cached per gold version)
  local - read GOLD_DIR ($DATA_DIR/gold, written by the DE pipeline) as is; also the fallback when the API fails
Gold holds aggregates only; photos, boxes and model metadata come from images.py.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import pandas as pd
import requests
import streamlit as st

from . import config


@dataclass
class Gold:
    cam: pd.DataFrame
    hourly: pd.DataFrame
    validation: pd.DataFrame | None
    version: str
    source: str
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- local
@st.cache_data(show_spinner=False)
def _read_local(path: str, mtime: float) -> pd.DataFrame:  # mtime only busts the cache
    return pd.read_parquet(path)


def _local_tables() -> tuple[dict[str, pd.DataFrame], str]:
    tables, mtimes = {}, []
    for name in config.GOLD_TABLES:
        p = config.GOLD_DIR / f"{name}.parquet"
        if p.exists():
            m = p.stat().st_mtime
            tables[name] = _read_local(str(p), m)
            mtimes.append(m)
    version = pd.Timestamp(max(mtimes), unit="s", tz="Asia/Bangkok").strftime("%Y-%m-%d %H:%M") if mtimes else "-"
    return tables, f"local files · {version}"


# ---------------------------------------------------------------- api
def _headers() -> dict:
    return {"X-API-Key": config.API_KEY} if config.API_KEY else {}


@st.cache_data(show_spinner=False, ttl=config.GOLD_TTL_S)
def _api_manifest(base: str) -> dict:
    r = requests.get(f"{base}/api/v1/gold/manifest", headers=_headers(), timeout=config.API_TIMEOUT_S)
    r.raise_for_status()
    return r.json()


@st.cache_data(show_spinner="Downloading gold tables…")
def _api_table(url: str, version: str) -> pd.DataFrame:  # version only keys the cache
    r = requests.get(url, headers=_headers(), timeout=max(30.0, config.API_TIMEOUT_S))
    r.raise_for_status()
    return pd.read_parquet(io.BytesIO(r.content))


def _table_url(url: str) -> str:
    """The manifest gives URLs for the browser (API_PUBLIC_BASE_URL). Inside Docker the dashboard reaches the API
    under another name (http://api:8080), so gold files served by the API are fetched through API_BASE_URL."""
    path = urlsplit(url).path
    if path.startswith("/api/v1/gold/files/"):
        return config.API_BASE_URL + path
    return url


def _api_tables() -> tuple[dict[str, pd.DataFrame], str]:
    if not config.API_BASE_URL:
        raise RuntimeError("GOLD_SOURCE=api but API_BASE_URL is not set")
    manifest = _api_manifest(config.API_BASE_URL)
    version = str(manifest.get("version", "?"))
    tables = {}
    for t in manifest.get("tables", []):
        if t.get("name") in config.GOLD_TABLES:
            tables[t["name"]] = _api_table(_table_url(t["url"]), version)
    return tables, f"API · {version}"


# ---------------------------------------------------------------- prepare
@st.cache_data(show_spinner=False)
def _prepare(cam: pd.DataFrame, hourly: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    cam = cam.copy()
    cam["camera_id"] = cam["camera_id"].astype(int)
    for c in ("location", "location_detail", "location_en", "location_detail_en", "khet_th", "khet_en",
              "khwaeng_th", "khwaeng_en"):
        if c in cam.columns:
            cam[c] = cam[c].astype("string").fillna("").str.strip()
    cam = cam.sort_values("camera_id").reset_index(drop=True)

    h = hourly.copy()
    h["camera_id"] = h["camera_id"].astype(int)
    ts = pd.to_datetime(h["capture_hour"])
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize("Asia/Bangkok")
    else:
        ts = ts.dt.tz_convert("Asia/Bangkok")
    h["capture_hour"] = ts
    h["date"] = ts.dt.date
    h["hour"] = ts.dt.hour
    h["dow"] = ts.dt.weekday
    if "is_weekend" not in h.columns:
        h["is_weekend"] = h["dow"] >= 5
    h["is_weekend"] = h["is_weekend"].astype(bool)
    drop = [c for c in ("has_incident_500m", "incident_categories", "aqi") if c in h.columns]
    h = h.drop(columns=drop)
    for c in ("sum_car", "sum_motorcycle", "sum_bus", "sum_truck", "sum_total_vehicles"):
        if c in h.columns:
            h[c] = h[c].astype("float64")
    return cam, h


def load_gold() -> Gold:
    warnings: list[str] = []
    source = config.GOLD_SOURCE
    tables: dict[str, pd.DataFrame] = {}
    version = "-"

    if source == "api":
        try:
            tables, version = _api_tables()
        except Exception as e:  # noqa: BLE001
            warnings.append(f"API gold load failed, using local files instead ({type(e).__name__}: {e})")
            source = "local"
    if not tables:
        tables, version = _local_tables()

    missing = [n for n in ("dim_camera", "mart_camera_hourly") if n not in tables]
    if missing:
        st.error(f"Missing gold tables: {', '.join(missing)} (looked in `{config.GOLD_DIR}`)")
        st.stop()

    cam, hourly = _prepare(tables["dim_camera"], tables["mart_camera_hourly"])
    return Gold(cam=cam, hourly=hourly, validation=tables.get("mart_traffic_validation"),
                version=version, source=config.GOLD_SOURCE, warnings=warnings)
