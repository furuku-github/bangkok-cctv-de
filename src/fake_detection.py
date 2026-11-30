"""Fake fact_detection with the contract schema, so gold marts and the dashboard can be built
before the real model lands. Deterministic (fixed seed) -> idempotent.

    python -m src.fake_detection
Reads silver/fact_image.parquet, writes silver/fact_detection_fake.parquet (valid images only).
Counts are Poisson around a per-camera level x an hour-of-day profile (rush hours 07-09, 17-19).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from contracts.schemas import validate
from src import config
from src.io import write_parquet

MODEL_VERSION = "fake-0.1"
SEED = 2110531
# mean vehicles per frame at profile 1.0
BASE_RATE = {"n_car": 8.0, "n_motorcycle": 6.0, "n_bus": 0.5, "n_truck": 0.8}
HOUR_PROFILE = np.array([0.2, 0.15, 0.1, 0.1, 0.2, 0.5, 0.9, 1.4, 1.5, 1.1, 0.9, 0.9,
                         1.0, 0.9, 0.9, 1.0, 1.2, 1.5, 1.6, 1.2, 0.9, 0.7, 0.5, 0.3])


def build_fake_detection(fact_image: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    img = fact_image.loc[fact_image.is_valid, ["image_id", "camera_id", "captured_at"]]
    img = img.sort_values("image_id").reset_index(drop=True)
    cams = np.sort(img.camera_id.unique())
    cam_level = dict(zip(cams, rng.lognormal(0.0, 0.5, len(cams))))
    lam = img.camera_id.map(cam_level).to_numpy(float) * HOUR_PROFILE[img.captured_at.dt.hour.to_numpy()]
    out = pd.DataFrame({"image_id": img.image_id.astype(str)})
    for col, rate in BASE_RATE.items():
        out[col] = rng.poisson(lam * rate).astype("int64")
    total = out[list(BASE_RATE)].sum(axis=1)
    out["mean_conf"] = np.where(total > 0, rng.uniform(0.45, 0.9, len(out)).round(3), np.nan)
    out["model_version"] = MODEL_VERSION
    return validate("fact_detection", out)


def run(out: Path | None = None) -> pd.DataFrame:
    df = build_fake_detection(pd.read_parquet(config.silver_path("fact_image")))
    write_parquet(df, out or config.silver_path("fact_detection_fake"))
    return df


if __name__ == "__main__":
    d = run()
    print(f"{len(d):,} rows -> {config.silver_path('fact_detection_fake')}")
