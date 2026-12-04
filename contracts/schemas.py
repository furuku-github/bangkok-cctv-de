"""Shared table contracts (source of truth). Self-contained: needs only pandas + pandera.

Other repos may copy this file *read-only* to validate what they read/write; never edit a copy.
Any change -> bump CONTRACT_VERSION, add a CHANGELOG.md entry, tell the affected repo.

    from contracts.schemas import validate
    validate("fact_detection", df)          # raises pandera.errors.SchemaErrors listing every problem

Type rules (checked by dtype *kind*, so int32/int64 or ns/us timestamps are all accepted):
  int    -> any integer dtype (nullable "Int64" only where the column is nullable)
  float  -> any float dtype
  str    -> object / string dtype holding Python str
  bool   -> bool (or nullable "boolean" where nullable)
  ts     -> tz-aware timestamp in Asia/Bangkok (naive or UTC timestamps are rejected)
  date   -> datetime.date values (Parquet date32)
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pandera.pandas as pa

CONTRACT_VERSION = "0.4.0"
TZ = "Asia/Bangkok"

REJECT_REASONS = ["unparseable_name", "unknown_camera", "corrupt", "blank", "too_small", "duplicate"]
INCIDENT_CATEGORIES = ["accident", "breakdown", "flood", "rain_report", "fire", "jam", "construction",
                       "diversion", "closure", "other"]
INCIDENT_RADIUS_M = 500
INCIDENT_WINDOW_H = 3  # mart_incident covers rel_hour in [-3, +3]


# ---------------------------------------------------------------- column helpers
def _kind(pred, label: str) -> pa.Check:
    return pa.Check(lambda s: bool(pred(s)), name=f"dtype_{label}", error=f"dtype must be {label}")


def _is_str(s: pd.Series) -> bool:
    return (pd.api.types.is_string_dtype(s) or s.dtype == object) and s.dropna().map(type).eq(str).all()


def _is_ts(s: pd.Series) -> bool:
    return isinstance(s.dtype, pd.DatetimeTZDtype) and str(s.dtype.tz) == TZ


def _is_date(s: pd.Series) -> bool:
    return s.dtype == object and s.dropna().map(lambda v: type(v) is date).all()


def col(kind: str, nullable: bool = False, checks: list[pa.Check] | None = None, **kw) -> pa.Column:
    preds = {"int": pd.api.types.is_integer_dtype, "float": pd.api.types.is_float_dtype,
             "bool": pd.api.types.is_bool_dtype, "str": _is_str, "ts": _is_ts, "date": _is_date}
    return pa.Column(None, checks=[_kind(preds[kind], kind), *(checks or [])], nullable=nullable, **kw)


def _unique_non_null(column: str) -> pa.Check:
    return pa.Check(lambda df: not df[column].dropna().duplicated().any(), name=f"{column}_unique")


GE0 = pa.Check.ge(0)


# ---------------------------------------------------------------- silver (published to R2 lake bucket silver/)
dim_camera = pa.DataFrameSchema(
    {
        "camera_id": col("int", unique=True),
        "location": col("str"),
        "location_detail": col("str"),
        "location_en": col("str", nullable=True),
        "location_detail_en": col("str", nullable=True),
        "location_code": col("str", nullable=True),
        "latitude": col("float", checks=[pa.Check.in_range(13.4, 14.2)]),
        "longitude": col("float", checks=[pa.Check.in_range(100.3, 101.0)]),
        "image_count": col("int", checks=[GE0]),
        "site_id": col("int"),
        "khet_th": col("str"),
        "khet_en": col("str"),
        "khwaeng_th": col("str"),
        "khwaeng_en": col("str"),
        "khwaeng_code": col("str"),
        "admin_match": col("str", checks=[pa.Check.isin(["within", "nearest"])]),
        "admin_dist_m": col("float", checks=[GE0]),
        # gold only (silver has no such columns): where mart_camera_hourly takes pm25 and temperature_c from
        "pm25_source_id": col("str", nullable=True, required=False),   # PCD station_code; null = none in range
        "temp_source_id": col("str", nullable=True, required=False),   # "open-meteo:<grid_lat>,<grid_lon>"
    },
    strict=True, ordered=False, name="dim_camera",
)

fact_image = pa.DataFrameSchema(
    {
        "image_id": col("str", nullable=True),           # null only when reject_reason = unparseable_name
        "camera_id": col("int", nullable=True),
        "captured_at": col("ts", nullable=True),
        "capture_date": col("date", nullable=True),
        "capture_hour": col("ts", nullable=True),
        "is_night_clock": col("bool", nullable=True),
        "gap_min": col("float", nullable=True, checks=[GE0]),
        "is_valid": col("bool"),
        "reject_reason": col("str", nullable=True, checks=[pa.Check.isin(REJECT_REASONS)]),
        "brightness": col("float", nullable=True, checks=[pa.Check.in_range(0, 255)]),
        "contrast": col("float", nullable=True, checks=[GE0]),
        "width": col("int", nullable=True),
        "height": col("int", nullable=True),
        "file_bytes": col("int", checks=[GE0]),
        "dhash": col("str", nullable=True),
        "file_name": col("str"),
        "path": col("str"),                               # "<camera_id>/<file_name>" inside cctv_images/
    },
    checks=[
        _unique_non_null("image_id"),
        pa.Check(lambda df: (df.is_valid == df.reject_reason.isna()).all(), name="valid_iff_no_reject_reason"),
        pa.Check(lambda df: df.loc[df.is_valid, ["image_id", "camera_id", "captured_at"]].notna().all().all(),
                 name="valid_rows_have_keys"),
    ],
    strict=True, ordered=False, name="fact_image",
)

# ---------------------------------------------------------------- written by the model repo (R2 landing bucket detection/)
fact_detection = pa.DataFrameSchema(
    {
        "image_id": col("str"),
        "n_car": col("int", checks=[GE0]),
        "n_motorcycle": col("int", checks=[GE0]),
        "n_bus": col("int", checks=[GE0]),
        "n_truck": col("int", checks=[GE0]),
        "mean_conf": col("float", nullable=True, checks=[pa.Check.in_range(0, 1)]),  # null if 0 detections
        "model_version": col("str"),
    },
    unique=["image_id", "model_version"],
    strict="filter",  # extra columns are allowed and dropped on read
    ordered=False, name="fact_detection",
)

# ---------------------------------------------------------------- gold (R2 lake bucket gold/) — draft, may change before v1
mart_camera_hourly = pa.DataFrameSchema(
    {
        "camera_id": col("int"),
        "site_id": col("int"),
        "khet_th": col("str"),
        "capture_hour": col("ts"),
        "n_images_valid": col("int", checks=[GE0]),
        "avg_car": col("float", nullable=True, checks=[GE0]),
        "avg_motorcycle": col("float", nullable=True, checks=[GE0]),
        "avg_bus": col("float", nullable=True, checks=[GE0]),
        "avg_truck": col("float", nullable=True, checks=[GE0]),
        "avg_total_vehicles": col("float", nullable=True, checks=[GE0]),
        "sum_car": col("int", nullable=True, checks=[GE0]),               # vehicles over all images of the hour
        "sum_motorcycle": col("int", nullable=True, checks=[GE0]),
        "sum_bus": col("int", nullable=True, checks=[GE0]),
        "sum_truck": col("int", nullable=True, checks=[GE0]),
        "sum_total_vehicles": col("int", nullable=True, checks=[GE0]),
        "precipitation_mm": col("float", nullable=True, checks=[GE0]),
        "rain_station_mm": col("float", nullable=True, checks=[GE0]),
        "temperature_c": col("float", nullable=True),
        "pm25": col("float", nullable=True, checks=[GE0]),
        "aqi": col("float", nullable=True, checks=[GE0]),
        "has_incident_500m": col("bool"),
        "incident_categories": col("str", nullable=True),  # sorted, comma-separated, e.g. "accident,flood"
        "is_holiday": col("bool"),
        "is_weekend": col("bool"),
        "is_night": col("bool"),
    },
    unique=["camera_id", "capture_hour"], strict=True, ordered=False, name="mart_camera_hourly",
)

mart_district_daily = pa.DataFrameSchema(
    {
        "khet_th": col("str"),
        "khet_en": col("str"),
        "date": col("date"),
        "n_cameras": col("int", checks=[GE0]),
        "n_images_valid": col("int", checks=[GE0]),
        "avg_total_vehicles": col("float", nullable=True, checks=[GE0]),
        "peak_hour": col("int", nullable=True, checks=[pa.Check.in_range(0, 23)]),
        "precipitation_mm": col("float", nullable=True, checks=[GE0]),
        "pm25": col("float", nullable=True, checks=[GE0]),
        "n_incidents": col("int", checks=[GE0]),
        "is_holiday": col("bool"),
        "is_weekend": col("bool"),
    },
    unique=["khet_th", "date"], strict=True, ordered=False, name="mart_district_daily",
)

mart_incident = pa.DataFrameSchema(
    {
        "eid": col("int"),
        "camera_id": col("int"),
        "distance_m": col("float", checks=[pa.Check.in_range(0, INCIDENT_RADIUS_M)]),
        "category": col("str", checks=[pa.Check.isin(INCIDENT_CATEGORIES)]),
        "incident_start": col("ts"),
        "rel_hour": col("int", checks=[pa.Check.in_range(-INCIDENT_WINDOW_H, INCIDENT_WINDOW_H)]),
        "capture_hour": col("ts"),
        "n_images_valid": col("int", checks=[GE0]),
        "avg_total_vehicles": col("float", nullable=True, checks=[GE0]),
    },
    unique=["eid", "camera_id", "rel_hour"], strict=True, ordered=False, name="mart_incident",
)

TRAFFIC_CATEGORIES = {"vehicle_type": ["car", "bus", "truck"], "period": ["07-09", "09-17", "17-19"]}

mart_traffic_validation = pa.DataFrameSchema(
    {
        "crossroads": col("str"),
        "road": col("str"),
        "site_id": col("int"),
        "n_cameras": col("int", checks=[pa.Check.ge(1)]),
        "match_dist_m": col("float", checks=[GE0]),
        "metric": col("str", checks=[pa.Check.isin(list(TRAFFIC_CATEGORIES))]),
        "category": col("str"),
        "survey_share": col("float", nullable=True, checks=[pa.Check.in_range(0, 1)]),
        "model_share": col("float", nullable=True, checks=[pa.Check.in_range(0, 1)]),
        "abs_diff": col("float", nullable=True, checks=[pa.Check.in_range(0, 1)]),
    },
    checks=[pa.Check(lambda df: all(c in TRAFFIC_CATEGORIES.get(m, []) for m, c in zip(df.metric, df.category)),
                     name="category_belongs_to_metric")],
    unique=["crossroads", "road", "site_id", "metric", "category"], strict=True, ordered=False,
    name="mart_traffic_validation",
)

SCHEMAS: dict[str, pa.DataFrameSchema] = {
    s.name: s for s in [dim_camera, fact_image, fact_detection, mart_camera_hourly, mart_district_daily,
                        mart_incident, mart_traffic_validation]
}


def validate(name: str, df: pd.DataFrame) -> pd.DataFrame:
    """Validate against the named contract; collects every failure (lazy) before raising."""
    return SCHEMAS[name].validate(df, lazy=True)
