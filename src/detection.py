"""Silver `fact_detection`: the model repo's delivered counts, checked before anything downstream may use them.

    python -m src.detection
Reads  $R2_LANDING_BUCKET/detection/fact_detection.parquet (written by the model repo; read-only here)
Writes $DATA_DIR/raw/detection/fetched=YYYY-MM-DD/fact_detection_<md5>.parquet   (bronze copy, write-once)
       $DATA_DIR/silver/fact_detection.parquet                                   (only if the gate passes)

The gate compares image ids with fact_image, not row counts: the model may run on every raw image, and rows of
images we rejected are ignored by gold. A full image file name is accepted as image_id and converted.
A delivery that fails the gate raises DeliveryRejected and leaves the previous silver file untouched.
"""
from __future__ import annotations

import os
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from contracts.schemas import validate
from src import config, r2
from src.io import write_once, write_parquet

COUNTS = ["n_car", "n_motorcycle", "n_bus", "n_truck"]
LANDING_KEY = "detection/fact_detection.parquet"
FAKE_PREFIX = "fake-"
ZERO_SHARE_WARN = 0.8     # a camera with more empty images than this is suspicious


class DeliveryRejected(ValueError):
    """The delivered file must not reach gold. The message lists everything to fix."""


class NotDelivered(RuntimeError):
    """A real delivery is required (or existed before) but none was found."""


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


# ---------------------------------------------------------------- settings
def max_missing_pct() -> float:
    return float(os.environ.get("DETECTION_MAX_MISSING_PCT") or 0.5)


def real_required() -> bool:
    return (os.environ.get("REQUIRE_REAL_DETECTION") or "").strip().lower() in {"1", "true", "yes"}


# ---------------------------------------------------------------- pure logic
def normalize_ids(det: pd.DataFrame, fact_image: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Replace full file names (NFC or NFD) by image_id. Ids that match nothing are left as they are.
    Returns (frame, number of converted rows)."""
    known = fact_image[fact_image.image_id.notna()]
    by_name = dict(zip(known.file_name.map(lambda s: unicodedata.normalize("NFC", s)), known.image_id))
    ids = set(known.image_id)
    mapped = det.image_id.map(lambda s: s if s in ids else by_name.get(unicodedata.normalize("NFC", s), s))
    return det.assign(image_id=mapped.astype(object)), int((mapped != det.image_id).sum())


def select_version(det: pd.DataFrame, model_version: str | None = None) -> pd.DataFrame:
    """The rows of one model_version; a file with several needs GOLD_MODEL_VERSION."""
    versions = sorted(det.model_version.unique())
    if model_version is None:
        if len(versions) > 1:
            raise DeliveryRejected(f"file has model_version {versions}; set GOLD_MODEL_VERSION to choose one")
        return det
    if model_version not in versions:
        raise DeliveryRejected(f"GOLD_MODEL_VERSION {model_version!r} is not in the file, which has {versions}")
    return det[det.model_version == model_version].reset_index(drop=True)


def inspect(det: pd.DataFrame, fact_image: pd.DataFrame, max_missing: float) -> Report:
    """Compare one model_version with fact_image. errors = reject, warnings = publish but look at them."""
    r = Report()
    valid = fact_image[fact_image.is_valid]
    ids, known = set(det.image_id), set(fact_image.image_id.dropna())
    missing = valid[~valid.image_id.isin(ids)]
    pct = 100 * len(missing) / len(valid) if len(valid) else 100.0
    unknown = sorted(ids - known)
    r.metrics = {"rows": len(det), "valid_images": len(valid), "missing_valid": len(missing),
                 "missing_pct": round(pct, 4), "unknown_ids": len(unknown),
                 "rows_of_rejected_images": len((ids & known) - set(valid.image_id)),
                 "model_version": ", ".join(sorted(det.model_version.unique()))}

    fake = sorted(v for v in det.model_version.unique() if v.startswith(FAKE_PREFIX))
    if fake:
        r.errors.append(f"model_version {fake} uses the prefix reserved for fake data ({FAKE_PREFIX})")
    dup = int(det.image_id.duplicated().sum())
    if dup:
        r.errors.append(f"{dup} rows repeat an image_id (expected one row per image)")
    if unknown:
        r.errors.append(f"{len(unknown)} image_id not in fact_image, e.g. {unknown[:3]}; expected "
                        "{camera_id}_{YYYYmmddHHMMSS} or the image file name")
    if len(missing):
        where = {"cameras": missing.camera_id.astype(int).value_counts().head(5).to_dict(),
                 "days": {str(k): int(v) for k, v in missing.capture_date.value_counts().items()}}
        text = (f"{len(missing)} of {len(valid)} valid images ({pct:.2f}%) have no row; most by camera "
                f"{where['cameras']}, by day {where['days']}, e.g. {missing.image_id.head(3).tolist()}")
        (r.errors if pct > max_missing else r.warnings).append(text + f" (limit {max_missing}%)")

    used = det[det.image_id.isin(set(valid.image_id))].merge(valid[["image_id", "camera_id"]], on="image_id")
    if len(used):
        total = used[COUNTS].sum(axis=1)
        r.metrics["zero_images_pct"] = round(100 * float((total == 0).mean()), 2)
        if (total == 0).all():
            r.errors.append("every valid image has 0 vehicles")
        else:
            for c in COUNTS:
                if (used[c] == 0).all():
                    r.warnings.append(f"{c} is 0 in every valid image")
        zero = (total == 0).groupby(used.camera_id).mean()
        bad = zero[zero > ZERO_SHARE_WARN]
        if len(bad) and not (total == 0).all():
            r.warnings.append(f"cameras with more than {ZERO_SHARE_WARN:.0%} empty images: "
                              f"{ {int(k): round(float(v), 2) for k, v in bad.items()} }")
    return r


def build_fact_detection(delivered: pd.DataFrame, fact_image: pd.DataFrame, max_missing: float = 0.5,
                         model_version: str | None = None) -> tuple[pd.DataFrame, Report]:
    """Delivered file -> silver fact_detection. Raises DeliveryRejected when it must not be used."""
    try:
        det = validate("fact_detection", delivered)
    except Exception as e:  # pandera SchemaErrors: every contract problem at once
        raise DeliveryRejected(f"contract fact_detection: {str(e)[:1500]}") from e
    det = select_version(det, model_version)
    det, converted = normalize_ids(det, fact_image)
    report = inspect(det, fact_image, max_missing)
    report.metrics["converted_ids"] = converted
    if report.errors:
        raise DeliveryRejected("delivery rejected:\n- " + "\n- ".join(report.errors))
    det = det.sort_values("image_id").reset_index(drop=True)
    return validate("fact_detection", det), report


# ---------------------------------------------------------------- run
def bronze_root() -> Path:
    return config.raw_dir() / "detection"


def keep_copy(path: Path, root: Path | None = None, fetched: date | None = None) -> Path:
    """Write-once bronze copy of the delivered bytes; the same content is kept only once."""
    root, name = root or bronze_root(), f"fact_detection_{r2.md5_of(path)[:12]}.parquet"
    have = sorted(root.glob(f"fetched=*/{name}"))
    if have:
        return have[0]
    dest = root / f"fetched={(fetched or date.today()).isoformat()}" / name
    write_once(dest, path.read_bytes())
    return dest


def fetch_landing(dest_dir: Path) -> Path | None:
    """The delivery on the R2 landing bucket (read-only), or None when R2 is not configured or the file is absent."""
    if not r2.enabled() or not r2.landing_bucket():
        return None
    return r2.get_file(LANDING_KEY, dest_dir / "fact_detection.parquet", bucket=r2.landing_bucket())


def run() -> Report | None:
    """Returns the report, or None when nothing is delivered and fake detections may be used."""
    out = config.silver_path("fact_detection")
    with tempfile.TemporaryDirectory() as tmp:
        src = fetch_landing(Path(tmp))
        if src is None:
            if real_required():
                raise NotDelivered(f"REQUIRE_REAL_DETECTION is set but R2 landing has no {LANDING_KEY} "
                                  f"({r2.skip_reason() if not r2.enabled() else 'file absent'})")
            if out.exists():
                raise NotDelivered(f"a real delivery was used before ({out}) but the file is gone from R2 landing; "
                                   "refusing to fall back to fake detections")
            return None
        copy = keep_copy(src)
    fact_image = pd.read_parquet(config.silver_path("fact_image"))
    det, report = build_fact_detection(pd.read_parquet(copy), fact_image, max_missing_pct(),
                                       os.environ.get("GOLD_MODEL_VERSION") or None)
    report.metrics["bronze_copy"] = str(copy)
    report.metrics["source"] = f"r2://{r2.landing_bucket()}/{LANDING_KEY}"
    write_parquet(det, out)
    return report


def read_silver() -> pd.DataFrame | None:
    path = config.silver_path("fact_detection")
    return validate("fact_detection", pd.read_parquet(path)) if path.exists() else None


if __name__ == "__main__":
    rep = run()
    print("not delivered yet: gold will use fact_detection_fake" if rep is None else rep.metrics)
    for w in rep.warnings if rep else []:
        print("WARNING", w)
