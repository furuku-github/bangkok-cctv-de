"""Longdo Traffic incidents -> bronze, one JSON per page.

    python -m scrapers.longdo [--since YYYY-MM-DD --until YYYY-MM-DD]
Endpoint: https://traffic.longdo.com/incident.json?page=N  -> {"item": [...], "pager": "<html>"}
  - ~10 incidents/page, newest first. Page 1 also carries old "sticky" items (seen back to 2022),
    so pages are located by the *recent* items only and silver dedupes + filters by date.
  - Page numbers drift as new incidents arrive -> binary-search the first page of the window each run.
Writes $DATA_DIR/raw/longdo/fetched=YYYY-MM-DD/page_NNNN.json
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from scrapers.http import Throttle, session
from src import config
from src.incident import iter_items
from src.io import write_json_once

URL = "https://traffic.longdo.com/incident.json"
STICKY_BEFORE = "2025"   # start_time strings older than this are sticky items, ignore for paging


def bronze_root() -> Path:
    return config.raw_dir() / "longdo"


class LongdoClient:
    def __init__(self, delay: float = 0.5):
        self.sess, self.throttle = session(), Throttle(delay)

    def page(self, n: int) -> dict:
        self.throttle.wait()
        r = self.sess.get(URL, params={"page": n}, timeout=30)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def span(payload: dict) -> tuple[str | None, str | None]:
        ts = sorted(str(x["start_time"]) for x in iter_items(payload)
                    if x.get("start_time") and str(x["start_time"]) >= STICKY_BEFORE)
        return (ts[0], ts[-1]) if ts else (None, None)

    def first_page(self, until: str, lo: int = 1, hi: int = 8000) -> int:
        """A page at or just before the first one whose newest recent item is older than `until`."""
        while hi - lo > 3:
            mid = (lo + hi) // 2
            _, newest = self.span(self.page(mid))
            lo, hi = (mid, hi) if newest and newest >= until else (lo, mid)
        return max(1, lo - 3)


def scrape(since: date, until: date, fetched: date | None = None, root: Path | None = None,
           client: LongdoClient | None = None, max_pages: int = 2000) -> list[Path]:
    """Save every page overlapping [since, until] (inclusive days)."""
    client = client or LongdoClient()
    out_dir = (root or bronze_root()) / f"fetched={(fetched or date.today()).isoformat()}"
    lo, hi = since.isoformat(), (until + timedelta(days=1)).isoformat()
    n, written = client.first_page(hi), []
    for _ in range(max_pages):
        payload = client.page(n)
        _, newest = client.span(payload)
        path = out_dir / f"page_{n:04d}.json"
        write_json_once(path, payload)
        written.append(path)
        # Judge by the newest item: one old pinned item must not end the walk while the page is still in the window.
        if newest is None or newest < lo:
            break
        n += 1
    return written


if __name__ == "__main__":
    s0, e0 = config.scrape_window()
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=date.fromisoformat, default=s0)
    ap.add_argument("--until", type=date.fromisoformat, default=e0)
    a = ap.parse_args()
    paths = scrape(a.since, a.until)
    print(f"{len(paths)} pages -> {paths[0].parent if paths else '-'}")
