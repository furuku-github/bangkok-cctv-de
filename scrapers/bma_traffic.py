"""BMA traffic counts (data.bangkok.go.th, CKAN open data) -> bronze.

    python -m scrapers.bma_traffic
Writes $DATA_DIR/raw/bma_traffic/fetched=YYYY-MM-DD/
    package.json         CKAN package_show answer, as received (the file list is read from here)
    <resource_id>.csv    one file per month, as received
    _manifest.json       url, time and HTTP status per file; written last = fetch is complete

Files already on disk for that day are not requested again.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

from scrapers.http import Throttle, session
from src import config
from src.io import write_json_once, write_once

HOST = "data.bangkok.go.th"
PACKAGE_URL = f"https://{HOST}/api/3/action/package_show?id=traffic_volume2569"
MANIFEST = "_manifest.json"
_RESOURCE_ID = re.compile(r"[0-9a-f-]{36}")


def bronze_root() -> Path:
    return config.raw_dir() / "bma_traffic"


def csv_resources(package: dict) -> list[dict]:
    """CSV resources of the package. Ids become file names and urls get requested, so both are checked."""
    out = [r for r in package["result"]["resources"] if (r.get("format") or "").upper() == "CSV"]
    for r in out:
        url = urlparse(r["url"])
        if not _RESOURCE_ID.fullmatch(r["id"]) or url.scheme != "https" or url.hostname != HOST:
            raise ValueError(f"unexpected resource {r['id']!r} {r['url']!r}")
    return out


def scrape(fetched: date | None = None, root: Path | None = None, sess=None, delay: float = 1.0) -> Path:
    out_dir = (root or bronze_root()) / f"fetched={(fetched or date.today()).isoformat()}"
    if (out_dir / MANIFEST).exists():
        return out_dir
    sess, throttle, files = sess or session(), Throttle(delay), {}

    def grab(name: str, url: str) -> Path:
        path = out_dir / name
        if not path.exists():
            throttle.wait()
            r = sess.get(url, timeout=60)
            r.raise_for_status()
            write_once(path, r.content)
        at = datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
        files[name] = {"url": url, "fetched_at": at, "status": 200}  # only 200 answers are ever written
        return path

    package = json.loads(grab("package.json", PACKAGE_URL).read_text(encoding="utf-8"))
    for r in csv_resources(package):
        grab(f"{r['id']}.csv", r["url"])
    write_json_once(out_dir / MANIFEST, {"files": files})
    return out_dir


def latest_complete(root: Path | None = None) -> Path | None:
    """Newest partition whose manifest exists (an interrupted fetch is ignored)."""
    done = sorted(p.parent for p in (root or bronze_root()).glob(f"fetched=*/{MANIFEST}"))
    return done[-1] if done else None


if __name__ == "__main__":
    print(scrape())
