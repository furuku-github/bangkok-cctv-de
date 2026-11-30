"""Course dataset (public Google Drive folder) -> bronze.

    python -m scrapers.course_dataset            # download (if needed) + extract
    python -m scrapers.course_dataset download   # download only

Two steps, both idempotent and write-once:
  1. download: every file in the shared folder (cctv_images.zip, cctv_info.csv) as received
     -> $DATA_DIR/raw/course/fetched=YYYY-MM-DD/<name>. Skipped when any earlier `fetched=`
     partition already holds the file, so the 1.6 GB zip is fetched once.
  2. extract:  zip -> $IMAGES_DIR/<camera_id>/<file>.jpg (names NFC-normalised, existing files skipped)
               csv -> $DATA_DIR/raw/reference/cctv_info.csv (write-once; refuses to overwrite a
               different file)

The folder id defaults to the course link; override with COURSE_DRIVE_FOLDER_ID.
Listing uses Drive's public `embeddedfolderview` page (no API key); downloads use gdown, which handles
the "can't scan large file for viruses" confirm page.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

from bs4 import BeautifulSoup

from scrapers.http import session
from src import config
from src.image_metadata import IMAGE_EXTS
from src.io import write_json_once

DEFAULT_FOLDER_ID = "1k2-KxXe4wbDmFGcGXI-pK7TdSXjBHTni"
LIST_URL = "https://drive.google.com/embeddedfolderview?id={folder_id}"
ZIP_NAME = "cctv_images.zip"
CSV_NAME = "cctv_info.csv"
EXPECTED = (ZIP_NAME, CSV_NAME)


@dataclass(frozen=True)
class DriveFile:
    file_id: str
    name: str


def folder_id() -> str:
    return os.environ.get("COURSE_DRIVE_FOLDER_ID", DEFAULT_FOLDER_ID)


def bronze_root() -> Path:
    return config.raw_dir() / "course"


# ---------------------------------------------------------------- listing
def parse_folder_listing(html: str) -> list[DriveFile]:
    """Parse Drive's embeddedfolderview HTML into (id, name) pairs."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for entry in soup.select("div.flip-entry[id^=entry-]"):
        title = entry.select_one(".flip-entry-title")
        if title:
            out.append(DriveFile(entry["id"].removeprefix("entry-"), title.get_text(strip=True)))
    return out


def list_folder(fid: str | None = None) -> list[DriveFile]:
    resp = session().get(LIST_URL.format(folder_id=fid or folder_id()), timeout=30)
    resp.raise_for_status()
    files = parse_folder_listing(resp.text)
    missing = set(EXPECTED) - {f.name for f in files}
    if missing:
        raise RuntimeError(f"Drive folder is missing {sorted(missing)}; found {[f.name for f in files]}")
    return files


# ---------------------------------------------------------------- download
def find_existing(name: str, root: Path | None = None) -> Path | None:
    """Newest `fetched=*/<name>` already in bronze, or None."""
    hits = sorted((root or bronze_root()).glob(f"fetched=*/{name}"))
    return hits[-1] if hits else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(today: date | None = None) -> dict[str, Path]:
    """Fetch every expected file not yet in bronze. Returns name -> bronze path."""
    import gdown  # heavy import, only needed here

    out: dict[str, Path] = {}
    todo = []
    for name in EXPECTED:
        existing = find_existing(name)
        if existing:
            out[name] = existing
        else:
            todo.append(name)
    if not todo:
        return out
    part = bronze_root() / f"fetched={(today or date.today()).isoformat()}"
    part.mkdir(parents=True, exist_ok=True)
    by_name = {f.name: f for f in list_folder()}
    for name in todo:
        dest, tmp = part / name, part / f"{name}.tmp"
        got = gdown.download(id=by_name[name].file_id, output=str(tmp), quiet=False)
        if not got or not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"gdown failed for {name} (Drive quota? retry later or place the file "
                               f"in {part} manually)")
        tmp.replace(dest)
        out[name] = dest
    manifest = {n: {"drive_id": by_name[n].file_id, "bytes": out[n].stat().st_size, "sha256": _sha256(out[n])}
                for n in todo}
    write_json_once(part / "_manifest.json", {"folder_id": folder_id(), "files": manifest})
    return out


# ---------------------------------------------------------------- extract
def member_target(member: str, images_dir: Path) -> Path | None:
    """Map a zip member to $IMAGES_DIR/<camera>/<file>; None for dirs, junk and unsafe paths."""
    p = PurePosixPath(unicodedata.normalize("NFC", member))
    if member.endswith("/") or "__MACOSX" in p.parts or p.name.startswith("."):
        return None
    if p.suffix.lower() not in IMAGE_EXTS or ".." in p.parts or p.is_absolute():
        return None
    parts = p.parts[1:] if p.parts and p.parts[0] == "cctv_images" else p.parts  # drop top folder
    if len(parts) != 2:  # expect <camera_id>/<file>
        return None
    return images_dir.joinpath(*parts)


def extract_images(zip_path: Path, images_dir: Path | None = None) -> dict[str, int]:
    """Extract images; files already present with the right size are skipped (resumable)."""
    images_dir = images_dir or config.images_dir()
    stats = {"extracted": 0, "skipped": 0, "ignored": 0}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            dest = member_target(info.filename, images_dir)
            if dest is None:
                stats["ignored"] += 1
                continue
            if dest.exists() and dest.stat().st_size == info.file_size:
                stats["skipped"] += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".tmp")
            with zf.open(info) as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            tmp.replace(dest)
            stats["extracted"] += 1
    return stats


def install_reference_csv(src: Path, dest: Path | None = None) -> bool:
    """Copy cctv_info.csv to reference/. Returns True if written; raises if a *different* file exists."""
    dest = dest or config.reference_dir() / CSV_NAME
    if dest.exists():
        if _sha256(dest) != _sha256(src):
            raise RuntimeError(f"{dest} differs from the Drive copy {src}; bronze is write-once, "
                               "resolve by hand")
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    tmp.replace(dest)
    return True


def scrape() -> dict:
    files = download()
    stats = extract_images(files[ZIP_NAME])
    stats["csv_written"] = install_reference_csv(files[CSV_NAME])
    return {**stats, **{k: str(v) for k, v in files.items()}}


if __name__ == "__main__":
    if sys.argv[1:] == ["download"]:
        print({k: str(v) for k, v in download().items()})
    else:
        print(json.dumps(scrape(), ensure_ascii=False, indent=2))
