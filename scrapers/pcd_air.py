"""Pollution Control Department (aqmthai.pcd.go.th) hourly station history -> bronze.

    python -m scrapers.pcd_air [--start YYYY-MM-DD --end YYYY-MM-DD]
Writes $DATA_DIR/raw/pcd_air/fetched=YYYY-MM-DD/
    stations.json         station list (whole country, as received)
    station_<code>.json   history of one Bangkok station over the window, as received
    _manifest.json        window + url, time and HTTP status per file; written last = fetch is complete

These are the website's own endpoints, not a published API: one request per station per run, >= 2 s apart,
at most 3 retries, and we stop (Blocked) on 403 / 429 / a non-JSON answer instead of working around it.
An interrupted run resumes: files already on disk for that day are not requested again.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime
from pathlib import Path

from scrapers.http import Throttle, session
from src import config
from src.io import write_json_once, write_once

BASE = "https://aqmthai.pcd.go.th/pcd/Ajaxs"
STATIONS_URL = f"{BASE}/getMapData?limit=9999"
MANIFEST = "_manifest.json"
MIN_DELAY_S = 2.0
PROVINCE = "กรุงเทพมหานคร"
_SAFE_CODE = re.compile(r"[A-Za-z0-9-]+")


class Blocked(RuntimeError):
    """The site refused us. Stop and report it; do not retry or work around it."""


def bronze_root() -> Path:
    return config.raw_dir() / "pcd_air"


def make_session():
    # 429 is not retried, and Retry-After is ignored (urllib3 would otherwise retry 429 because of it).
    return session(retries=3, backoff=2.0, status_forcelist=(500, 502, 503, 504), respect_retry_after=False)


def history_url(serial: int, start: date, end: date) -> str:
    return (f"{BASE}/getStationHistory?serial={int(serial)}&timeframe=hourly"
            f"&sdate={start.isoformat()}&edate={end.isoformat()}&stime=0&etime=23")


def bangkok_stations(payload: dict) -> list[dict]:
    """Bangkok rows by province name (coordinates cannot be trusted: 1BKK1004 is placed in Khon Kaen)."""
    out = [s for s in payload["data"] if (s.get("province") or "").strip() == PROVINCE]
    for s in out:
        if not _SAFE_CODE.fullmatch(s["name_en"]):
            raise ValueError(f"unexpected station code {s['name_en']!r}")
    return sorted(out, key=lambda s: s["name_en"])


def fetch_json(sess, url: str) -> bytes:
    """Body of a 200 JSON answer, unchanged."""
    r = sess.get(url, timeout=60)
    if r.status_code in (403, 429):
        raise Blocked(f"HTTP {r.status_code} from {url}")
    r.raise_for_status()
    try:
        json.loads(r.content)
    except ValueError as e:
        raise Blocked(f"non-JSON answer (captcha or block page?) from {url}") from e
    return r.content


def scrape(start: date, end: date, fetched: date | None = None, root: Path | None = None, sess=None,
           delay: float = MIN_DELAY_S) -> Path:
    out_dir = (root or bronze_root()) / f"fetched={(fetched or date.today()).isoformat()}"
    window = {"start": start.isoformat(), "end": end.isoformat()}
    manifest = out_dir / MANIFEST
    if manifest.exists():
        have = json.loads(manifest.read_text(encoding="utf-8"))["window"]
        if have != window:
            raise RuntimeError(f"{out_dir} already holds window {have}; bronze is write-once, retry tomorrow")
        return out_dir

    # The window is pinned before the first request so a resumed run cannot mix two windows.
    write_json_once(out_dir / "_window.json", window)
    pinned = json.loads((out_dir / "_window.json").read_text(encoding="utf-8"))
    if pinned != window:
        raise RuntimeError(f"{out_dir} was started with window {pinned}; bronze is write-once, retry tomorrow")

    sess, throttle, files = sess or make_session(), Throttle(delay), {}

    def grab(name: str, url: str) -> dict:
        path = out_dir / name
        if not path.exists():
            throttle.wait()
            write_once(path, fetch_json(sess, url))
        at = datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
        files[name] = {"url": url, "fetched_at": at, "status": 200}  # only 200 answers are ever written
        return json.loads(path.read_text(encoding="utf-8"))

    for s in bangkok_stations(grab("stations.json", STATIONS_URL)):
        grab(f"station_{s['name_en']}.json", history_url(s["serial"], start, end))
    write_json_once(manifest, {"window": window, "files": files})
    return out_dir


def latest_complete(root: Path | None = None) -> Path | None:
    """Newest partition whose manifest exists (an interrupted fetch is ignored)."""
    done = sorted(p.parent for p in (root or bronze_root()).glob(f"fetched=*/{MANIFEST}"))
    return done[-1] if done else None


if __name__ == "__main__":
    s0, e0 = config.scrape_window()
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=date.fromisoformat, default=s0)
    ap.add_argument("--end", type=date.fromisoformat, default=e0)
    a = ap.parse_args()
    print(scrape(a.start, a.end))
