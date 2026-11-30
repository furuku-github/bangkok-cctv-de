"""Silver `holiday` from the newest bronze BOT holiday partition.

    python -m src.holiday
Bronze item: {"holidayDescription": "วันแม่แห่งชาติ", "date": "วันพุธ 12", "month": "สิงหาคม", "year": "2569"}
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import pandas as pd

from src import config
from src.io import latest_partition, write_parquet

MONTHS_TH = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม",
             "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
_DAY = re.compile(r"(\d{1,2})\s*$")   # "วันพุธ 12" -> 12
COLUMNS = ["date", "name_th"]


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", str(s)).strip()


def parse_holidays(payload: dict) -> pd.DataFrame:
    rows = []
    for it in payload.get("holidayCalendarLists", []):
        m = _DAY.search(_nfc(it.get("date", "")))
        month = _nfc(it.get("month", ""))
        if not m or month not in MONTHS_TH:
            continue
        year = int(it["year"]) - 543
        rows.append((pd.Timestamp(year=year, month=MONTHS_TH.index(month) + 1, day=int(m[1])).date(),
                     _nfc(it.get("holidayDescription", ""))))
    return pd.DataFrame(rows, columns=COLUMNS)


def build_holiday(files: list[Path]) -> pd.DataFrame:
    frames = [parse_holidays(json.loads(f.read_text(encoding="utf-8"))["payload"]) for f in files]
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
    return df.drop_duplicates("date").sort_values("date").reset_index(drop=True)


def run(root: Path | None = None, out: Path | None = None) -> pd.DataFrame:
    part = latest_partition(root or config.raw_dir() / "bot_holiday", "fetched")
    files = sorted(part.glob("holiday_*.json")) if part else []
    if not files:
        raise FileNotFoundError("no bronze BOT holiday JSON; run `python -m scrapers.bot_holiday` first")
    df = build_holiday(files)
    write_parquet(df, out or config.silver_path("holiday"))
    return df


if __name__ == "__main__":
    d = run()
    print(f"{len(d)} holidays, {d.date.min()} -> {d.date.max()}")
