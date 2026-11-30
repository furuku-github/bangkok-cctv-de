"""Small I/O helpers shared by src/ and scrapers/."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd


def write_parquet(df: pd.DataFrame, path: Path) -> Path:
    """Write atomically (tmp file + rename) so a failed run never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(path)
    return path


def write_once(path: Path, content: bytes | str) -> bool:
    """Bronze rule: never overwrite. Returns False when the file already exists."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if isinstance(content, str):
        tmp.write_text(content, encoding="utf-8")
    else:
        tmp.write_bytes(content)
    tmp.replace(path)
    return True


def write_json_once(path: Path, obj: Any) -> bool:
    return write_once(path, json.dumps(obj, ensure_ascii=False))


def latest_partition(root: Path, key: str) -> Path | None:
    """Newest `<key>=YYYY-MM-DD` folder under root, or None."""
    pat = re.compile(rf"^{re.escape(key)}=\d{{4}}-\d{{2}}-\d{{2}}$")
    parts = sorted(p for p in root.glob(f"{key}=*") if p.is_dir() and pat.match(p.name))
    return parts[-1] if parts else None
