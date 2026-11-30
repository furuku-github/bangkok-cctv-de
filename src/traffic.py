"""Silver `traffic_survey` (long format) from bronze BMA traffic-count CSVs.

    python -m src.traffic
One source row = one road (leg) of a junction on the day it was counted; motorcycles are not counted.
Key = (source_month, row_no, period, vehicle_type). row_no is needed: one junction lists the same road twice
on the same day with different counts.

Handled file differences: `Lat.`/`Lon.` vs `Lat`/`Long`, ISO vs M/D/YYYY dates, "7,147" and "-" (= 0), and a
counting date appended to the junction name, moved to `note` (other parentheses are part of the name).
An unknown column layout, date or number raises instead of being guessed.
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pandas as pd

from scrapers import bma_traffic
from src import config
from src.io import write_parquet

PERIODS = {"7-9": "07-09", "9-17": "09-17", "17-19": "17-19"}
VEHICLE_TYPES = {"Car": "car", "Van": "van", "Bus": "bus", "Minibus": "minibus", "Truck": "truck",
                 "3Cycle": "three_wheeler"}
COLUMNS = ["survey_date", "crossroads", "road", "note", "lat", "lon", "period", "vehicle_type", "count",
           "total_matches", "source_month", "row_no"]
LAT_RANGE, LON_RANGE = (13.4, 14.2), (100.3, 101.0)

_MONTHS = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน",
           "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
_MONTH_NAME = re.compile(rf"({'|'.join(_MONTHS)})\s*(25\d\d)")
_DATE_NOTE = re.compile(r"\(\s*(\d{1,2}\s*[ก-๙.]+\s*\d{2,4})\s*\)")
_RENAME = {"No": "row_no", "Date": "date", "Crossroads": "crossroads", "Road": "road", "Total_Vol": "total",
           "Lat.": "lat", "Lat": "lat", "Lon.": "lon", "Lon": "lon", "Long": "lon"}


def source_month(resource_name: str) -> str:
    """'ปริมาณจราจรเดือนกรกฎาคม 2569' -> '2026-07'."""
    m = _MONTH_NAME.search(resource_name)
    if not m:
        raise ValueError(f"no Thai month and year in resource name {resource_name!r}")
    return f"{int(m[2]) - 543}-{_MONTHS.index(m[1]) + 1:02d}"


def parse_count(s: str) -> int:
    t = s.strip().replace(",", "")
    return 0 if t == "-" else int(t)


def parse_date(s: str):
    s = s.strip()
    fmt = "%Y-%m-%d" if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", s) else "%m/%d/%Y"
    return pd.to_datetime(s, format=fmt).date()


def split_note(crossroads: str) -> tuple[str, str | None]:
    m = _DATE_NOTE.search(crossroads)
    name = _DATE_NOTE.sub(" ", crossroads)
    return " ".join(name.split()), m[1] if m else None


def parse_month(content: bytes, month: str) -> pd.DataFrame:
    """One monthly CSV -> COLUMNS (18 rows per source row)."""
    raw = pd.read_csv(io.BytesIO(content), dtype=str, encoding="utf-8-sig", keep_default_na=False)
    raw.columns = [_RENAME.get(c.strip(), c.strip()) for c in raw.columns]
    raw = raw[(raw != "").any(axis=1)]
    counts = {f"{v}_{p}": (PERIODS[p], VEHICLE_TYPES[v]) for p in PERIODS for v in VEHICLE_TYPES}
    expected = set(counts) | set(_RENAME.values())
    if set(raw.columns) != expected:
        raise ValueError(f"{month}: columns differ: {sorted(set(raw.columns) ^ expected)}")

    df = pd.DataFrame({"row_no": raw.row_no.map(int), "survey_date": raw.date.map(parse_date),
                       "source_month": month, "road": raw.road.map(lambda s: " ".join(s.split()))})
    wrong = [str(d) for d in df.survey_date if d.strftime("%Y-%m") != month]
    if wrong:
        raise ValueError(f"{month}: dates outside the month: {wrong[:5]}")
    names = raw.crossroads.map(split_note)
    df["crossroads"], df["note"] = names.map(lambda t: t[0]), names.map(lambda t: t[1]).astype(object)
    lat, lon = (pd.to_numeric(raw[c].str.strip(), errors="coerce").astype("float64") for c in ("lat", "lon"))
    ok = lat.between(*LAT_RANGE) & lon.between(*LON_RANGE)      # a half-broken pair is useless: null both
    df["lat"], df["lon"] = lat.where(ok), lon.where(ok)

    n = raw[list(counts)].map(parse_count)
    df["total_matches"] = n.sum(axis=1) == raw.total.map(parse_count)
    out = pd.concat([df.assign(period=p, vehicle_type=v, count=n[c]) for c, (p, v) in counts.items()])
    return out.astype({"count": "int64"})[COLUMNS]


def build_traffic_survey(files: list[tuple[str, bytes]]) -> pd.DataFrame:
    """files = [(source_month, csv content)]."""
    if not files:
        raise ValueError("no BMA traffic CSV")
    df = pd.concat([parse_month(content, month) for month, content in files], ignore_index=True)
    key = ["source_month", "row_no", "period", "vehicle_type"]
    df["note"] = df.note.astype(object).where(df.note.notna(), None)
    return df.sort_values(key).reset_index(drop=True)


def run(root: Path | None = None, out: Path | None = None) -> pd.DataFrame:
    part = bma_traffic.latest_complete(root)
    if part is None:
        raise FileNotFoundError("no complete BMA traffic fetch; run `python -m scrapers.bma_traffic`")
    package = json.loads((part / "package.json").read_text(encoding="utf-8"))
    files = [(source_month(r["name"]), (part / f"{r['id']}.csv").read_bytes())
             for r in bma_traffic.csv_resources(package)]
    df = build_traffic_survey(files)
    write_parquet(df, out or config.silver_path("traffic_survey"))
    return df


if __name__ == "__main__":
    d = run()
    print(f"{len(d):,} rows | {d.source_month.nunique()} months | {d.crossroads.nunique()} junctions")
