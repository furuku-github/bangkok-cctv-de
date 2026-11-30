"""Silver `dim_camera`: one row per camera, cleaned names + site + district/subdistrict.

    python -m src.dim_camera
Reads  $DATA_DIR/raw/reference/cctv_info.csv and subdistricts.geojson
Writes $DATA_DIR/silver/dim_camera.parquet
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import pandas as pd

from src import config
from src.geo import AdminIndex, cluster_within
from src.io import write_parquet

SITE_RADIUS_M = 50.0
BKK_PRO_CODE = "10"

# Upstream boundary file truncates one district name.
NAME_FIXES = {"ป้อมปราบศัตรูพ่า": "ป้อมปราบศัตรูพ่าย"}

# e.g. "TF-KS-01-วงเวียนใหญ่", "TF2-JJ-S66-02-สะพานลอย…", "BR-05-01-แยกสีลม-นราธิวาส"
_CODE_PREFIX = re.compile(r"^([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)-(?=[^A-Za-z0-9])")
_EN_PLACEHOLDERS = {"", "0", "-", "connect bmacctv", "nan", "none"}

COLUMNS = [
    "camera_id", "location", "location_detail", "location_en", "location_detail_en", "location_code",
    "latitude", "longitude", "image_count", "site_id", "khet_th", "khet_en", "khwaeng_th", "khwaeng_en",
    "khwaeng_code", "admin_match", "admin_dist_m",
]


def nfc(s: Any) -> Any:
    return unicodedata.normalize("NFC", s).strip() if isinstance(s, str) else s


def split_location_code(location: str) -> tuple[str | None, str]:
    m = _CODE_PREFIX.match(location)
    return (m[1], location[m.end():]) if m else (None, location)


def clean_en(s: Any) -> str | None:
    if not isinstance(s, str) or s.strip().lower() in _EN_PLACEHOLDERS:
        return None
    return s.strip()


def load_bkk_features(geojson: dict[str, Any]) -> list[dict[str, Any]]:
    feats = [f for f in geojson["features"] if str(f["properties"].get("pro_code")) == BKK_PRO_CODE]
    for f in feats:
        p = f["properties"]
        for k in ("amp_th", "tam_th"):
            p[k] = NAME_FIXES.get(nfc(p[k]), nfc(p[k]))
    return feats


def build_dim_camera(cctv: pd.DataFrame, geojson: dict[str, Any]) -> pd.DataFrame:
    df = cctv.copy()
    for c in ("location", "location_detail", "location_en", "location_detail_en"):
        df[c] = df[c].map(nfc)

    split = df["location"].map(split_location_code)
    df["location_code"] = split.map(lambda t: t[0])
    df["location"] = split.map(lambda t: t[1])
    df["location_en"] = df["location_en"].map(clean_en)
    df["location_detail_en"] = df["location_detail_en"].map(clean_en)
    df["camera_id"] = df["camera_id"].astype("int64")
    df["image_count"] = df["image_count"].astype("int64")

    df["site_id"] = cluster_within(df.latitude.values, df.longitude.values, SITE_RADIUS_M)

    idx = AdminIndex(load_bkk_features(geojson))
    admin = [idx.locate(lat, lon) for lat, lon in zip(df.latitude, df.longitude)]
    df["khet_th"] = [p["amp_th"] for p, _, _ in admin]
    df["khet_en"] = [p["amp_en"] for p, _, _ in admin]
    df["khwaeng_th"] = [p["tam_th"] for p, _, _ in admin]
    df["khwaeng_en"] = [p["tam_en"] for p, _, _ in admin]
    df["khwaeng_code"] = [str(p["tam_code"]) for p, _, _ in admin]
    df["admin_match"] = [m for _, m, _ in admin]
    df["admin_dist_m"] = [d for _, _, d in admin]

    # ip_address is deliberately dropped (internal network address, not needed).
    return df[COLUMNS].sort_values("camera_id").reset_index(drop=True)


def run(cctv_csv: Path | None = None, boundary: Path | None = None, out: Path | None = None) -> pd.DataFrame:
    ref = config.reference_dir()
    cctv = pd.read_csv(cctv_csv or ref / "cctv_info.csv")
    geojson = json.loads((boundary or ref / "subdistricts.geojson").read_text(encoding="utf-8"))
    df = build_dim_camera(cctv, geojson)
    write_parquet(df, out or config.silver_path("dim_camera"))
    return df


if __name__ == "__main__":
    d = run()
    print(f"{len(d)} cameras | {d.site_id.nunique()} sites | {d.khet_th.nunique()} khet | "
          f"{d.khwaeng_th.nunique()} khwaeng | admin_match: {d.admin_match.value_counts().to_dict()}")
