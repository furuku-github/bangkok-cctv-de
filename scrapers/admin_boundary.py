"""Bangkok subdistrict polygons (chingchai/OpenGISData-Thailand) -> bronze reference file.

    python -m scrapers.admin_boundary
Writes $DATA_DIR/raw/reference/subdistricts.geojson once (skipped when the file is already there).
The URL is pinned to one commit and the download must match its md5, so every fresh run gets the same 154
subdistricts that dim_camera.NAME_FIXES was written for, even if the upstream repo changes the file again.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from scrapers.http import session
from src import config
from src.io import write_once

COMMIT = "625e85d6aa0c8168248a8c6132036d92eda2abb0"   # 2026-10-18, the version every result so far used
URL = f"https://raw.githubusercontent.com/chingchai/OpenGISData-Thailand/{COMMIT}/subdistricts.geojson"
MD5 = "5db01d3a244fefc2fd51cc6e21930caf"
FILE_NAME = "subdistricts.geojson"


class BoundaryMismatch(ValueError):
    """The downloaded file is not the pinned version."""


def path() -> Path:
    return config.reference_dir() / FILE_NAME


def check(data: bytes) -> None:
    got = hashlib.md5(data).hexdigest()  # noqa: S324 - integrity check, not security
    if got != MD5:
        raise BoundaryMismatch(f"{URL} has md5 {got}, expected {MD5}")


def download(dest: Path | None = None, fetch=None) -> dict:
    """Returns {"path", "downloaded", "md5_ok"}. An existing file is kept as is (bronze is write-once)."""
    dest = dest or path()
    if dest.exists():
        ok = hashlib.md5(dest.read_bytes()).hexdigest() == MD5  # noqa: S324
        return {"path": dest, "downloaded": False, "md5_ok": ok}
    if fetch is None:
        r = session().get(URL, timeout=120)
        r.raise_for_status()
        data = r.content
    else:
        data = fetch(URL)
    check(data)
    write_once(dest, data)
    return {"path": dest, "downloaded": True, "md5_ok": True}


if __name__ == "__main__":
    print(download())
