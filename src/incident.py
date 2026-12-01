"""Silver `incident` from bronze Longdo pages (all fetched= partitions, deduped by eid).

    python -m src.incident
Keeps incidents whose start_time is inside the scrape window and whose point lies inside Bangkok.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import shapely
from shapely.prepared import prep

from src import config
from src.dim_camera import load_bkk_features
from src.geo import AdminIndex
from src.io import write_parquet

COLUMNS = ["eid", "title", "title_en", "category", "severity", "lat", "lon", "start_time", "stop_time",
           "create_time", "source"]

# (pattern, category) - first match wins. Longdo titles start with the incident type.
CATEGORY_RULES: list[tuple[str, str]] = [
    (r"อุบัติเหตุ", "accident"),
    (r"รถเสีย", "breakdown"),
    (r"น้ำท่วม", "flood"),
    (r"ฝนตก", "rain_report"),
    (r"เพลิงไหม้|ไฟไหม้", "fire"),
    (r"รถติด|การจราจรติดขัด", "jam"),
    (r"ก่อสร้าง", "construction"),
    (r"เบี่ยง", "diversion"),
    (r"ถนนปิด|ปิดการจราจร|ปิดถนน|ปิด", "closure"),
]
FOLLOW_UP = "คืบหน้า"   # "คืบหน้า…" = update of an earlier report -> dropped


def classify(title: str | None) -> str | None:
    """Category from the Thai title; None for follow-up posts."""
    if not isinstance(title, str) or not title.strip():
        return "other"
    t = unicodedata.normalize("NFC", title).strip()
    if t.startswith(FOLLOW_UP):
        return None
    head = t.split()[0]
    for text in (head, t):          # prefer the leading type word, then search the whole title
        for pat, cat in CATEGORY_RULES:
            if re.search(pat, text):
                return cat
    return "other"


def iter_items(obj) -> list[dict]:
    """Collect every dict carrying a start_time, wherever it sits in the Longdo payload."""
    out, stack = [], [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, list):
            stack.extend(reversed(o))
        elif isinstance(o, dict):
            if "start_time" in o:
                out.append(o)
            else:
                stack.extend(o.values())
    return out


def _items(path: Path) -> list[dict]:
    return iter_items(json.loads(path.read_text(encoding="utf-8")))


def _to_bkk_time(s: pd.Series) -> pd.Series:
    t = pd.to_datetime(s.replace({"": None, "0000-00-00 00:00:00": None}), errors="coerce")
    return t.dt.tz_localize(config.TZ) if t.dt.tz is None else t.dt.tz_convert(config.TZ)


def build_incident(items: list[dict], bkk_polygon, since: date, until: date) -> pd.DataFrame:
    if not items:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.DataFrame(items).rename(columns={"createtime": "create_time"})   # Longdo's name for it
    for c in ("title_en", "create_time", "severity", "stop_time"):
        if c not in df:
            df[c] = None
    df = df.drop_duplicates("eid", keep="last")
    df["title"] = df["title"].map(lambda s: unicodedata.normalize("NFC", s).strip() if isinstance(s, str) else s)
    df["lat"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["lon"] = pd.to_numeric(df["longitude"], errors="coerce")
    for c in ("start_time", "stop_time", "create_time"):
        df[c] = _to_bkk_time(df[c].astype("string"))
    df["severity"] = pd.to_numeric(df["severity"], errors="coerce").astype("Int64")
    df["title_en"] = df["title_en"].replace({"": None})
    df["category"] = df["title"].map(classify)
    df["source"] = "longdo"

    lo = pd.Timestamp(since, tz=config.TZ)
    hi = pd.Timestamp(until + timedelta(days=1), tz=config.TZ)
    df = df[df["category"].notna() & df["start_time"].between(lo, hi, inclusive="left")]
    df = df.dropna(subset=["lat", "lon"])
    inside = prep(bkk_polygon)
    df = df[[inside.contains(shapely.Point(x, y)) for x, y in zip(df["lon"], df["lat"])]]
    df["eid"] = df["eid"].astype("int64")
    return df[COLUMNS].sort_values("start_time").reset_index(drop=True)


def run(root: Path | None = None, boundary: Path | None = None, out: Path | None = None) -> pd.DataFrame:
    root = root or config.raw_dir() / "longdo"
    files = sorted(root.glob("fetched=*/page_*.json"))
    items = [it for f in files for it in _items(f)]
    geo = json.loads((boundary or config.reference_dir() / "subdistricts.geojson").read_text(encoding="utf-8"))
    since, until = config.scrape_window()
    df = build_incident(items, AdminIndex(load_bkk_features(geo)).union(), since, until)
    write_parquet(df, out or config.silver_path("incident"))
    return df


if __name__ == "__main__":
    d = run()
    print(d["category"].value_counts().to_string(), f"\n{len(d):,} Bangkok incidents")
