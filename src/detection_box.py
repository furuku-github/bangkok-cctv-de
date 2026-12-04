"""Silver `fact_detection_box`: one row per detected vehicle, for the image API (bounding boxes on the photo).

    python -m src.detection_box
Reads  $R2_LANDING_BUCKET/detection/fact_detection_bbox.parquet   one row per box (written by the model repo)
       $R2_LANDING_BUCKET/detection/fact_detection.parquet        per-image counts of the same run, which also
                                                                  lists the images where the model found nothing
Writes $DATA_DIR/raw/detection_box/fetched=YYYY-MM-DD/{fact_detection_bbox,fact_detection}_<md5>.parquet  (bronze)
       $DATA_DIR/silver/fact_detection_box.parquet

Silver columns: image_id, model_version, box_idx, class, score, x1, y1, x2, y2.
An image the model processed but found no vehicle in gets one row with box_idx and the box columns null, so
"processed, nothing found" and "not processed yet" stay different. The run may cover only part of the images:
coverage is not checked here (gold does not read this table). Boxes and counts of the same image must agree.
"""
from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

from src import config, r2
from src.detection import normalize_ids
from src.io import write_once, write_parquet

BOX_KEY = "detection/fact_detection_bbox.parquet"
COUNT_KEY = "detection/fact_detection.parquet"
CLASSES = ("car", "motorcycle", "bus", "truck")
BOX_COLS = ["image_id", "model_version", "box_idx", "class", "score", "x1", "y1", "x2", "y2"]
COUNTS = {f"n_{c}": c for c in CLASSES}


class BoxesRejected(ValueError):
    """The delivered boxes must not be served. The message lists every problem."""


# ---------------------------------------------------------------- pure logic
def build_fact_detection_box(boxes: pd.DataFrame, counts: pd.DataFrame, fact_image: pd.DataFrame) -> pd.DataFrame:
    """Delivered boxes + counts -> silver table. Raises BoxesRejected listing every problem."""
    missing = [c for c in BOX_COLS if c not in boxes.columns]
    if missing:
        raise BoxesRejected(f"box file lacks columns {missing}")
    boxes, _ = normalize_ids(boxes[BOX_COLS].copy(), fact_image)
    counts, _ = normalize_ids(counts[["image_id", "model_version", *COUNTS]].copy(), fact_image)
    errors = []
    known = set(fact_image.image_id.dropna())
    for name, df in (("boxes", boxes), ("counts", counts)):
        unknown = sorted(set(df.image_id) - known)
        if unknown:
            errors.append(f"{name}: {len(unknown)} image_id not in fact_image, e.g. {unknown[:3]}")
        fake = sorted(v for v in df.model_version.unique() if str(v).startswith("fake-"))
        if fake:
            errors.append(f"{name}: model_version {fake} is reserved for fake data")
    bad_class = sorted(set(boxes["class"].dropna()) - set(CLASSES))
    if bad_class:
        errors.append(f"unknown classes {bad_class}; expected {list(CLASSES)}")
    if boxes[["score", "x1", "y1", "x2", "y2"]].isna().any().any():
        errors.append("boxes have null score or coordinates")
    if not boxes.score.between(0, 1).all():
        errors.append("score outside 0-1")
    if ((boxes.x1 >= boxes.x2) | (boxes.y1 >= boxes.y2) | (boxes[["x1", "y1"]] < 0).any(axis=1)).any():
        errors.append("boxes with x1 >= x2, y1 >= y2 or negative coordinates")
    if boxes.duplicated(["image_id", "model_version", "box_idx"]).any():
        errors.append("repeated (image_id, model_version, box_idx)")
    if counts.duplicated(["image_id", "model_version"]).any():
        errors.append("counts repeat (image_id, model_version)")

    per_image = (boxes.groupby(["image_id", "model_version", "class"]).size().unstack(fill_value=0)
                 .reindex(columns=list(CLASSES), fill_value=0))
    joined = counts.set_index(["image_id", "model_version"]).join(per_image, how="outer").fillna(0)
    no_count = joined.index.difference(counts.set_index(["image_id", "model_version"]).index)
    if len(no_count):
        errors.append(f"{len(no_count)} images have boxes but no counts row, e.g. {list(no_count[:3])}")
    differ = joined[(joined[list(COUNTS)].to_numpy() != joined[list(CLASSES)].to_numpy()).any(axis=1)]
    if len(differ):
        errors.append(f"{len(differ)} images where counts differ from boxes, e.g. {list(differ.index[:3])}")
    if errors:
        raise BoxesRejected("boxes rejected:\n- " + "\n- ".join(errors))

    seen = boxes.set_index(["image_id", "model_version"]).index
    empty = counts.loc[~counts.set_index(["image_id", "model_version"]).index.isin(seen), ["image_id", "model_version"]]
    out = pd.concat([boxes, empty.assign(**{c: None for c in BOX_COLS[2:]})], ignore_index=True)
    out = out.astype({"image_id": "string", "model_version": "string", "box_idx": "Int64", "class": "string",
                      "score": "float64", "x1": "float64", "y1": "float64", "x2": "float64", "y2": "float64"})
    return out.sort_values(["model_version", "image_id", "box_idx"], na_position="first").reset_index(drop=True)


# ---------------------------------------------------------------- run
def bronze_root() -> Path:
    return config.raw_dir() / "detection_box"


def keep_copy(src: Path, stem: str, root: Path | None = None, fetched: date | None = None) -> Path:
    """Write-once bronze copy; the same content is kept only once."""
    root, name = root or bronze_root(), f"{stem}_{r2.md5_of(src)[:12]}.parquet"
    have = sorted(root.glob(f"fetched=*/{name}"))
    if have:
        return have[0]
    dest = root / f"fetched={(fetched or date.today()).isoformat()}" / name
    write_once(dest, src.read_bytes())
    return dest


def fetch(tmp_dir: Path) -> tuple[Path, Path] | None:
    """Download both landing files (read-only bucket). None when R2 or the files are not there."""
    if not r2.enabled() or not r2.landing_bucket():
        return None
    got = [r2.get_file(k, tmp_dir / k.replace("/", "__"), bucket=r2.landing_bucket()) for k in (BOX_KEY, COUNT_KEY)]
    return None if None in got else (got[0], got[1])


def run() -> dict | None:
    """Returns metrics, or None when nothing is delivered (the previous silver file, if any, stays)."""
    with tempfile.TemporaryDirectory() as tmp:
        files = fetch(Path(tmp))
        if files is None:
            return None
        box_copy, count_copy = keep_copy(files[0], "fact_detection_bbox"), keep_copy(files[1], "fact_detection")
    fact_image = pd.read_parquet(config.silver_path("fact_image"), columns=["image_id", "file_name", "is_valid"])
    out = build_fact_detection_box(pd.read_parquet(box_copy), pd.read_parquet(count_copy), fact_image)
    write_parquet(out, config.silver_path("fact_detection_box"))
    return metrics(out, fact_image) | {"bronze_boxes": str(box_copy), "bronze_counts": str(count_copy)}


def metrics(out: pd.DataFrame, fact_image: pd.DataFrame) -> dict:
    valid = set(fact_image.loc[fact_image.is_valid, "image_id"])
    images = out.drop_duplicates(["image_id", "model_version"])
    return {"rows": len(out), "boxes": int(out.box_idx.notna().sum()), "images": len(images),
            "cameras": int(images.image_id.str.split("_").str[0].nunique()),
            "valid_images_covered_pct": round(100 * len(set(images.image_id) & valid) / max(len(valid), 1), 2),
            "model_version": ", ".join(sorted(out.model_version.unique()))}


if __name__ == "__main__":
    print(run() or "R2 not configured or nothing in the landing bucket")
