"""Publish contract-checked tables to the team share folder ($SHARE_DIR, Pond's Google Drive)
and read back what teammates write there.

    python -m src.share            # publish silver dim_camera + fact_image + contract docs

Layout (see contracts/README.md):
    $SHARE_DIR/_manifest.json
    $SHARE_DIR/contracts/*.md, schemas.py      copies, read-only for teammates
    $SHARE_DIR/silver/<table>.parquet          written here
    $SHARE_DIR/detection/fact_detection.parquet written by the model repo; never written here
    $SHARE_DIR/gold/<mart>.parquet             written here
Every file is validated first and written atomically (tmp + rename) so a sync never uploads half a file.
When Drive sync is configured (src/gdrive.py) every published file is then pushed to the Drive placeholder
of the same path, and fact_detection is pulled from Drive before it is read.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from contracts.schemas import CONTRACT_VERSION, validate
from src import config, gdrive
from src.io import write_parquet

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
CONTRACT_FILES = ["README.md", "fact_detection.md", "gold.md", "CHANGELOG.md", "schemas.py"]
SILVER_TABLES = ["dim_camera", "fact_image"]
GOLD_TABLES = ["dim_camera", "mart_camera_hourly", "mart_district_daily", "mart_incident",
               "mart_traffic_validation"]
DETECTION_FILE = "detection/fact_detection.parquet"
MANIFEST = "_manifest.json"


def published_paths(layer: str | None = None, manifest: bool = True) -> list[str]:
    """Paths this repo writes into the share (= the placeholders Drive needs). layer=None -> all.
    manifest=False drops _manifest.json, which every publish rewrites (so per-layer checks skip it)."""
    tables = {"silver": SILVER_TABLES, "gold": GOLD_TABLES}
    out = [MANIFEST] if manifest else []
    if layer in (None, "silver"):
        out += [f"contracts/{f}" for f in CONTRACT_FILES]
    for lay in ([layer] if layer else ["silver", "gold"]):
        out += [f"{lay}/{t}.parquet" for t in tables[lay]]
    return out


def _push(root: Path, rels: list[str]) -> dict:
    """Mirror to Drive when configured; returns rel -> md5 (empty when local-only)."""
    if not gdrive.enabled():
        return {}
    return {rel: f.md5 for rel, f in gdrive.sync_up(root, rels).items()}


def _copy_atomic(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    tmp.replace(dest)


def _update_manifest(root: Path, layer: str, tables: dict[str, int]) -> dict:
    path = root / MANIFEST
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    manifest["contract_version"] = CONTRACT_VERSION
    manifest.setdefault("tables", {})
    for name, rows in tables.items():
        manifest["tables"][f"{layer}/{name}"] = {"rows": rows, "published_at": now}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    return manifest


def publish_contract_docs(root: Path | None = None) -> list[Path]:
    root = root or config.share_dir()
    out = []
    for name in CONTRACT_FILES:
        _copy_atomic(CONTRACTS_DIR / name, root / "contracts" / name)
        out.append(root / "contracts" / name)
    _push(root, [f"contracts/{n}" for n in CONTRACT_FILES])
    return out


def publish_tables(frames: dict[str, pd.DataFrame], layer: str, root: Path | None = None) -> dict[str, Path]:
    """Validate every frame first (all-or-nothing), then write <root>/<layer>/<name>.parquet."""
    if layer not in {"silver", "gold"}:
        raise ValueError(f"layer must be silver or gold, not {layer!r} (detection/ belongs to the model repo)")
    root = root or config.share_dir()
    checked = {name: validate(name, df) for name, df in frames.items()}
    paths = {name: write_parquet(df, root / layer / f"{name}.parquet") for name, df in checked.items()}
    _update_manifest(root, layer, {n: len(df) for n, df in checked.items()})
    _push(root, [f"{layer}/{n}.parquet" for n in checked] + [MANIFEST])
    return paths


def publish_gold(root: Path | None = None) -> dict[str, Path]:
    frames = {n: pd.read_parquet(config.gold_path(n)) for n in GOLD_TABLES}
    return publish_tables(frames, "gold", root)


def publish_silver(root: Path | None = None) -> dict[str, Path]:
    frames = {n: pd.read_parquet(config.silver_path(n)) for n in SILVER_TABLES}
    paths = publish_tables(frames, "silver", root)
    publish_contract_docs(root)
    return paths


def detection_path(root: Path | None = None) -> Path:
    return (root or config.share_dir()) / DETECTION_FILE


def fetch_detection(root: Path | None = None) -> Path | None:
    """Local path of the delivered file (pulled from Drive when configured); None if not delivered yet."""
    path = detection_path(root)
    if gdrive.enabled() and not gdrive.fetch(DETECTION_FILE, path):
        return None
    return path if path.exists() else None


def read_detection(root: Path | None = None) -> pd.DataFrame | None:
    """The model repo's fact_detection (pulled from Drive when configured), contract-checked;
    None if not delivered yet."""
    path = fetch_detection(root)
    return validate("fact_detection", pd.read_parquet(path)) if path else None


if __name__ == "__main__":
    for name, p in publish_silver().items():
        print(f"{name} -> {p}")
