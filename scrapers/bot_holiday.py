"""Bank of Thailand financial-institution holidays -> bronze JSON, one file per Buddhist-era year.

    python -m scrapers.bot_holiday
The page https://www.bot.or.th/th/financial-institutions-holiday.html renders its table client-side
from the component endpoint below (found in the page source / network tab), so we fetch that JSON.
Writes $DATA_DIR/raw/bot_holiday/fetched=YYYY-MM-DD/holiday_<BE year>.json (skips existing files).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from scrapers.http import Throttle, session
from src import config
from src.io import write_json_once

PAGE_URL = "https://www.bot.or.th/th/financial-institutions-holiday.html"
URL = ("https://www.bot.or.th/content/bot/th/financial-institutions-holiday/"
       "jcr:content/root/container/holidaycalendar_copy.model.{be_year}.json")


def bronze_root() -> Path:
    return config.raw_dir() / "bot_holiday"


def be_years(start: date, end: date) -> list[int]:
    return list(range(start.year + 543, end.year + 544))


def scrape(years: list[int] | None = None, today: date | None = None, root: Path | None = None,
           delay: float = 1.0) -> list[Path]:
    years = years or be_years(*config.scrape_window())
    out_dir = (root or bronze_root()) / f"fetched={(today or date.today()).isoformat()}"
    sess, throttle, paths = session(), Throttle(delay), []
    for y in years:
        path = out_dir / f"holiday_{y}.json"
        if not path.exists():
            throttle.wait()
            r = sess.get(URL.format(be_year=y), timeout=30)
            r.raise_for_status()
            payload = r.json()  # raises on the HTML maintenance page -> retry later
            write_json_once(path, {"source": URL.format(be_year=y), "be_year": y, "payload": payload})
        paths.append(path)
    return paths


if __name__ == "__main__":
    for p in scrape():
        print(p)
