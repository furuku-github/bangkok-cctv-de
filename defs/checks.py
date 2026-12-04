"""Asset checks: every silver asset has at least one. Logic reads the parquet the asset wrote."""

import json

import dagster as dg
import pandas as pd

from contracts.schemas import validate
from scrapers import bma_traffic, pcd_air
from src import air, config, detection, detection_box, lake_r2, r2
from src.image_metadata import IMAGE_EXTS, REJECT_REASONS
from src.incident import CATEGORY_RULES

ERROR, WARN = dg.AssetCheckSeverity.ERROR, dg.AssetCheckSeverity.WARN


def _read(name: str) -> pd.DataFrame:
    return pd.read_parquet(config.silver_path(name))


def _result(ok: bool, severity=ERROR, **meta) -> dg.AssetCheckResult:
    return dg.AssetCheckResult(passed=bool(ok), severity=severity, metadata=meta)


def _is_bkk_tz(s: pd.Series) -> bool:
    return str(getattr(s.dt, "tz", None)) == config.TZ


# ---------------------------------------------------------------- bronze: course dataset
N_CAMERAS = 100
IMAGES_PER_CAMERA = (604, 631)  # range stated in the course brief


@dg.asset_check(asset="cctv_info", blocking=True)
def cctv_info_shape() -> dg.AssetCheckResult:
    """100 cameras, unique camera_id, coordinates present."""
    df = pd.read_csv(config.reference_dir() / "cctv_info.csv")
    return _result(len(df) == N_CAMERAS and df.camera_id.is_unique
                   and df[["latitude", "longitude"]].notna().all().all(),
                   rows=len(df), duplicate_ids=int(df.camera_id.duplicated().sum()))


@dg.asset_check(asset="cctv_images", blocking=True)
def cctv_images_complete() -> dg.AssetCheckResult:
    """One folder per camera in cctv_info, image count per folder within the brief's 604-631 range."""
    root = config.images_dir()
    cams = set(pd.read_csv(config.reference_dir() / "cctv_info.csv").camera_id.astype(str))
    counts = {d.name: sum(1 for f in d.iterdir() if f.suffix.lower() in IMAGE_EXTS and not f.name.startswith("."))
              for d in root.iterdir() if d.is_dir()} if root.is_dir() else {}
    lo, hi = IMAGES_PER_CAMERA
    out_of_range = {k: v for k, v in counts.items() if not lo <= v <= hi}
    return _result(set(counts) == cams and not out_of_range,
                   folders=len(counts), images=sum(counts.values()),
                   missing_folders=sorted(cams - set(counts))[:20],
                   out_of_range=dg.MetadataValue.json(out_of_range))


# ---------------------------------------------------------------- dim_camera
@dg.asset_check(asset="dim_camera", blocking=True)
def dim_camera_keys() -> dg.AssetCheckResult:
    """camera_id unique, coordinates and khet present, no ip_address column."""
    df = _read("dim_camera")
    return _result(df.camera_id.is_unique and df[["latitude", "longitude", "khet_th"]].notna().all().all()
                   and "ip_address" not in df.columns,
                   rows=len(df), duplicate_ids=int(df.camera_id.duplicated().sum()))


@dg.asset_check(asset="dim_camera")
def dim_camera_admin_within() -> dg.AssetCheckResult:
    """Every camera should fall inside a Bangkok subdistrict polygon."""
    df = _read("dim_camera")
    n = int((df.admin_match != "within").sum())
    return _result(n == 0, WARN, nearest_matches=n, max_admin_dist_m=float(df.admin_dist_m.max()))


# ---------------------------------------------------------------- fact_image
@dg.asset_check(asset="fact_image", blocking=True)
def fact_image_keys() -> dg.AssetCheckResult:
    """image_id unique among valid rows; timestamps tz-aware Asia/Bangkok; reasons in the known set."""
    df = _read("fact_image")
    valid = df[df.is_valid]
    bad_reason = set(df.reject_reason.dropna()) - set(REJECT_REASONS)
    return _result(valid.image_id.notna().all() and valid.image_id.is_unique and _is_bkk_tz(df.captured_at)
                   and not bad_reason,
                   duplicate_valid_ids=int(valid.image_id.duplicated().sum()), unknown_reasons=sorted(bad_reason),
                   tz=str(df.captured_at.dt.tz))


@dg.asset_check(asset="fact_image")
def fact_image_valid_rate() -> dg.AssetCheckResult:
    """At least 90% of images usable."""
    df = _read("fact_image")
    rate = float(df.is_valid.mean()) if len(df) else 0.0
    return _result(rate >= 0.9, WARN, valid_rate=rate,
                   rejects=dg.MetadataValue.json(df.reject_reason.value_counts().to_dict()))


@dg.asset_check(asset="fact_image")
def fact_image_daylight_tz() -> dg.AssetCheckResult:
    """Timezone sanity: midday (11-14h) must be brighter than the darkest clock hour present."""
    df = _read("fact_image")
    v = df[df.is_valid]
    by_hour = v.groupby(v.captured_at.dt.hour).brightness.mean()
    noon = by_hour.reindex(range(11, 15)).mean()
    darkest_hour = int(by_hour.idxmin()) if len(by_hour) else -1
    return _result(len(by_hour) > 0 and noon > by_hour.min() and not (11 <= darkest_hour <= 14), WARN,
                   noon_brightness=float(noon) if pd.notna(noon) else None, darkest_hour=darkest_hour,
                   brightness_by_hour=dg.MetadataValue.json({int(k): round(float(x), 1)
                                                             for k, x in by_hour.items()}))


@dg.asset_check(asset="fact_image")
def fact_image_in_scrape_window() -> dg.AssetCheckResult:
    """SCRAPE_START/SCRAPE_END must cover every image date, else external joins will be empty."""
    df = _read("fact_image")
    start, end = config.scrape_window()
    d = df.captured_at.dropna().dt.date
    return _result(len(d) == 0 or (d.min() >= start and d.max() <= end),
                   image_first=str(d.min()) if len(d) else None, image_last=str(d.max()) if len(d) else None,
                   scrape_start=str(start), scrape_end=str(end))


# ---------------------------------------------------------------- external silver
@dg.asset_check(asset="weather_hourly", blocking=True)
def weather_hourly_complete() -> dg.AssetCheckResult:
    """Every grid cell has every hour of the scrape window; precipitation >= 0."""
    df = _read("weather_hourly")
    start, end = config.scrape_window()
    expected = ((end - start).days + 1) * 24
    per_cell = df.groupby(["grid_lat", "grid_lon"]).time.nunique()
    return _result(len(df) > 0 and _is_bkk_tz(df.time) and (per_cell == expected).all()
                   and (df.precipitation_mm.dropna() >= 0).all(),
                   grid_cells=len(per_cell), expected_hours=expected,
                   min_hours=int(per_cell.min()) if len(per_cell) else 0)


@dg.asset_check(asset="holiday")
def holiday_parsed() -> dg.AssetCheckResult:
    """Page parsed into >= 10 unique dates."""
    df = _read("holiday")
    return _result(len(df) >= 10 and df.date.is_unique, rows=len(df))


@dg.asset_check(asset="incident", blocking=True)
def incident_keys() -> dg.AssetCheckResult:
    """eid unique, categories known, coordinates present, times Asia/Bangkok."""
    df = _read("incident")
    known = {c for _, c in CATEGORY_RULES} | {"other"}
    return _result(df.eid.is_unique and set(df.category) <= known and df[["lat", "lon"]].notna().all().all()
                   and (len(df) == 0 or _is_bkk_tz(df.start_time)),
                   rows=len(df), by_category=dg.MetadataValue.json(df.category.value_counts().to_dict()))


@dg.asset_check(asset="pcd_air_raw", blocking=True)
def pcd_air_raw_complete() -> dg.AssetCheckResult:
    """Newest complete fetch has one history file per Bangkok station in its station list."""
    part = pcd_air.latest_complete()
    if part is None:
        return _result(False, status="no complete fetch")
    stations = pcd_air.bangkok_stations(json.loads((part / "stations.json").read_text(encoding="utf-8")))
    missing = [s["name_en"] for s in stations if not (part / f"station_{s['name_en']}.json").exists()]
    return _result(len(stations) > 0 and not missing, stations=len(stations), missing=missing, dir=str(part))


@dg.asset_check(asset="air_hourly", blocking=True)
def air_hourly_valid() -> dg.AssetCheckResult:
    """(station, time) unique; no negative value left; pm25 in 0-500; time in the window, Asia/Bangkok, on the hour."""
    df = _read("air_hourly")
    start, end = config.scrape_window()
    dup = int(df.duplicated(["station_code", "time"]).sum())
    negative = int((df[air.VALUES] < 0).sum().sum())
    tz_ok = _is_bkk_tz(df.time)
    in_window = bool(df.time.dt.date.between(start, end).all()) and bool((df.time == df.time.dt.floor("h")).all())
    return _result(len(df) > 0 and dup == 0 and negative == 0 and tz_ok and in_window
                   and df.pm25.dropna().between(0, 500).all(),
                   rows=len(df), duplicates=dup, negatives=negative, first=str(df.time.min()), last=str(df.time.max()),
                   non_null=dg.MetadataValue.json({c: int(n) for c, n in df[air.VALUES].count().items()}))


@dg.asset_check(asset="air_station", blocking=True)
def air_station_enough_pm25() -> dg.AssetCheckResult:
    """station_code unique and at least 5 Bangkok stations have pm25 in the window."""
    df = _read("air_station")
    n = int((df.n_hours_with_pm25 > 0).sum())
    return _result(df.station_code.is_unique and n >= 5, stations=len(df), with_pm25=n,
                   with_rain=int((df.n_hours_with_rain > 0).sum()))


@dg.asset_check(asset="camera_air_station", blocking=True)
def camera_air_station_keys() -> dg.AssetCheckResult:
    """Exactly one row per camera of dim_camera; stations exist; distances within the limit."""
    df, st = _read("camera_air_station"), set(_read("air_station").station_code)
    used = set(df.nearest_air_station_code.dropna()) | set(df.nearest_rain_station_code.dropna())
    dist = df[["air_station_dist_m", "rain_station_dist_m"]].max().max()
    ok = (df.camera_id.is_unique and set(df.camera_id) == set(_read("dim_camera").camera_id) and used <= st
          and not dist > config.air_station_max_dist_m())
    return _result(ok, rows=len(df), stations_used=len(used))


@dg.asset_check(asset="camera_air_station")
def camera_air_station_coverage() -> dg.AssetCheckResult:
    """At least half of the cameras have a PM2.5 station (warn only). Rain coverage is reported."""
    df = _read("camera_air_station")
    rate = float(df.nearest_air_station_code.notna().mean())
    return _result(rate >= 0.5, WARN, pm25_rate=rate, rain_rate=float(df.nearest_rain_station_code.notna().mean()),
                   median_air_dist_m=float(df.air_station_dist_m.median()))


@dg.asset_check(asset="bma_traffic_raw", blocking=True)
def bma_traffic_raw_complete() -> dg.AssetCheckResult:
    """Newest complete fetch holds every CSV listed in its package.json."""
    part = bma_traffic.latest_complete()
    if part is None:
        return _result(False, status="no complete fetch")
    res = bma_traffic.csv_resources(json.loads((part / "package.json").read_text(encoding="utf-8")))
    missing = [r["name"] for r in res if not (part / f"{r['id']}.csv").exists()]
    return _result(len(res) >= 1 and not missing, files=len(res), missing=missing)


@dg.asset_check(asset="traffic_survey", blocking=True)
def traffic_survey_valid() -> dg.AssetCheckResult:
    """>= 1 month; key unique; counts >= 0; only note/lat/lon may be null. Wrong totals are reported, not failed."""
    df = _read("traffic_survey")
    dup = int(df.duplicated(["source_month", "row_no", "period", "vehicle_type"]).sum())
    nulls = int(df.drop(columns=["note", "lat", "lon"]).isna().sum().sum())
    legs = df.drop_duplicates(["source_month", "row_no"])
    return _result(df.source_month.nunique() >= 1 and dup == 0 and nulls == 0 and (df["count"] >= 0).all(),
                   rows=len(df), months=int(df.source_month.nunique()), duplicates=dup, nulls=nulls,
                   legs=len(legs), legs_total_mismatch=int((~legs.total_matches).sum()),
                   legs_bad_coordinates=int(legs.lat.isna().sum()))


# ---------------------------------------------------------------- detection
def _detection_coverage(det: pd.DataFrame) -> dict:
    img = _read("fact_image")
    valid, known, ids = set(img.loc[img.is_valid, "image_id"]), set(img.image_id.dropna()), set(det.image_id)
    return {"missing_valid": len(valid - ids), "unknown_ids": len(ids - known)}


@dg.asset_check(asset="fact_detection_fake", blocking=True)
def fact_detection_fake_contract() -> dg.AssetCheckResult:
    """Passes the fact_detection contract and covers every valid image exactly once."""
    det = validate("fact_detection", _read("fact_detection_fake"))
    cov = _detection_coverage(det)
    return _result(cov["missing_valid"] == 0 and cov["unknown_ids"] == 0, rows=len(det), **cov)


@dg.asset_check(asset="detection_ingest", blocking=True)
def detection_ingest_complete() -> dg.AssetCheckResult:
    """Silver fact_detection passes the contract, has no fake or unknown rows and misses at most
    DETECTION_MAX_MISSING_PCT of the valid images. Nothing delivered yet = passes (see _delivered)."""
    det = detection.read_silver()
    if det is None:
        return _result(not detection.real_required(), status="not delivered yet")
    rep = detection.inspect(det, _read("fact_image"), detection.max_missing_pct())
    return _result(not rep.errors, errors=dg.MetadataValue.json(rep.errors), **rep.metrics)


@dg.asset_check(asset="detection_ingest")
def detection_ingest_delivered() -> dg.AssetCheckResult:
    """A real delivery is in use (warn while gold still runs on fake detections)."""
    det = detection.read_silver()
    return _result(det is not None, WARN, status="real" if det is not None else "not delivered: gold uses fake data")


@dg.asset_check(asset="detection_ingest")
def detection_ingest_plausible() -> dg.AssetCheckResult:
    """Nothing suspicious in the counts: a class always 0, cameras almost always empty, a few missing images."""
    det = detection.read_silver()
    if det is None:
        return _result(True, WARN, status="not delivered yet")
    rep = detection.inspect(det, _read("fact_image"), detection.max_missing_pct())
    return _result(not rep.warnings, WARN, warnings=dg.MetadataValue.json(rep.warnings))


@dg.asset_check(asset="detection_box_ingest", blocking=True)
def detection_box_consistent() -> dg.AssetCheckResult:
    """Silver fact_detection_box: ids in fact_image, known classes, valid boxes, no repeated box.
    No file yet = passes (the image API then marks every valid image not_processed)."""
    path = config.silver_path("fact_detection_box")
    if not path.exists():
        return _result(True, status="not delivered yet")
    df = pd.read_parquet(path)
    img = _read("fact_image")
    boxes = df[df.box_idx.notna()]
    bad = (sorted(set(df.image_id) - set(img.image_id.dropna()))[:3]
           + sorted(set(boxes["class"]) - set(detection_box.CLASSES))
           + ([] if ((boxes.x1 < boxes.x2) & (boxes.y1 < boxes.y2) & boxes.score.between(0, 1)).all() else ["box"]))
    return _result(not bad and not df.duplicated(["image_id", "model_version", "box_idx"]).any(),
                   problems=dg.MetadataValue.json(bad), **detection_box.metrics(df, img))


# ---------------------------------------------------------------- gold
def _gold(name: str) -> pd.DataFrame:
    return pd.read_parquet(config.gold_path(name))


def _sums_match_avgs(h: pd.DataFrame) -> bool:
    """sum = avg x k, where k (images with counts) is a whole number between 1 and n_images_valid."""
    if not h.sum_total_vehicles.isna().equals(h.avg_total_vehicles.isna()):
        return False
    x = h[h.avg_total_vehicles > 0]
    k = (x.sum_total_vehicles / x.avg_total_vehicles).astype(float)
    zero = h[h.avg_total_vehicles == 0]
    return bool(((k - k.round()).abs() < 1e-6).all() and k.between(1, x.n_images_valid).all()
                and (zero.sum_total_vehicles == 0).all())


@dg.asset_check(asset="mart_camera_hourly", blocking=True)
def mart_camera_hourly_conserves() -> dg.AssetCheckResult:
    """Contract passes; every valid image of fact_image is counted exactly once; sums agree with averages."""
    h = validate("mart_camera_hourly", _gold("mart_camera_hourly"))
    n_valid = int(_read("fact_image").is_valid.sum())
    sums_ok = _sums_match_avgs(h)
    return _result(int(h.n_images_valid.sum()) == n_valid and sums_ok, sums_consistent=sums_ok, rows=len(h),
                   valid_images=n_valid,
                   counted=int(h.n_images_valid.sum()), hours_with_incident=int(h.has_incident_500m.sum()),
                   hours_missing_counts=int(h.avg_total_vehicles.isna().sum()))


@dg.asset_check(asset="mart_camera_hourly", blocking=True)
def mart_camera_hourly_has_counts() -> dg.AssetCheckResult:
    """Hours that have valid images also have vehicle counts (up to DETECTION_MAX_MISSING_PCT may lack them),
    so detections that join to nothing can never be published."""
    h = _gold("mart_camera_hourly")
    need = h[h.n_images_valid > 0]
    pct = 100 * float(need.avg_total_vehicles.isna().mean()) if len(need) else 100.0
    return _result(pct <= detection.max_missing_pct(), hours_with_images=len(need), hours_without_counts_pct=pct)


@dg.asset_check(asset="mart_district_daily", blocking=True)
def mart_district_daily_consistent() -> dg.AssetCheckResult:
    """Contract passes; image and vehicle totals equal mart_camera_hourly's."""
    d = validate("mart_district_daily", _gold("mart_district_daily"))
    h = _gold("mart_camera_hourly")
    veh_h = float((h.avg_total_vehicles * h.n_images_valid).sum())
    veh_d = float((d.avg_total_vehicles * d.n_images_valid).sum())
    ok = int(d.n_images_valid.sum()) == int(h.n_images_valid.sum()) and abs(veh_h - veh_d) < 1e-6 * max(veh_h, 1)
    return _result(ok, rows=len(d), khet=int(d.khet_th.nunique()), vehicles_hourly=veh_h, vehicles_district=veh_d)


@dg.asset_check(asset="mart_incident", blocking=True)
def mart_incident_contract() -> dg.AssetCheckResult:
    """Contract passes (distance <= 500 m, rel_hour in window); each (eid, camera) has the full window."""
    i = validate("mart_incident", _gold("mart_incident"))
    full = i.groupby(["eid", "camera_id"]).rel_hour.nunique()
    return _result(bool((full == full.max()).all()) if len(i) else True, rows=len(i),
                   incidents=int(i.eid.nunique()), pairs=len(full))


@dg.asset_check(asset="mart_traffic_validation", blocking=True)
def mart_traffic_validation_shares() -> dg.AssetCheckResult:
    """Contract passes; survey and model shares each sum to 1 per leg and metric (where present)."""
    t = validate("mart_traffic_validation", _gold("mart_traffic_validation"))
    s = t.groupby(["crossroads", "road", "site_id", "metric"])[["survey_share", "model_share"]].sum(min_count=3)
    off = int(((s - 1).abs() > 1e-9).sum().sum())
    diff = t.groupby("metric").abs_diff.mean()
    return _result(off == 0, rows=len(t), shares_not_summing_to_1=off, null_model_share=int(t.model_share.isna().sum()),
                   mean_abs_diff=dg.MetadataValue.json({k: round(float(v), 4) for k, v in diff.items() if pd.notna(v)}))


@dg.asset_check(asset="mart_traffic_validation")
def mart_traffic_validation_matched() -> dg.AssetCheckResult:
    """At least 3 surveyed junctions have a camera within the radius (warn only)."""
    t = _gold("mart_traffic_validation")
    total = _read("traffic_survey").crossroads.nunique()
    n = int(t.crossroads.nunique())
    return _result(n >= 3, WARN, junctions_matched=n, junctions_surveyed=int(total),
                   sites=int(t.site_id.nunique()), radius_m=config.traffic_match_radius_m())


@dg.asset_check(asset="gold_dim_camera")
def gold_dim_camera_contract() -> dg.AssetCheckResult:
    """Contract passes, matches silver dim_camera plus the two source ids, and cameras with the same
    pm25_source_id / temp_source_id have the same pm25 / temperature_c in every hour of mart_camera_hourly."""
    g = validate("dim_camera", _gold("dim_camera"))
    extra = ["pm25_source_id", "temp_source_id"]
    same_as_silver = g.drop(columns=extra).equals(_read("dim_camera"))
    h = _gold("mart_camera_hourly").merge(g[["camera_id", *extra]], on="camera_id")
    mixed = {v: int((h.dropna(subset=[s]).groupby([s, "capture_hour"])[v].nunique() > 1).sum())
             for s, v in (("pm25_source_id", "pm25"), ("temp_source_id", "temperature_c"))}
    return _result(same_as_silver and set(extra) <= set(g.columns) and not any(mixed.values()),
                   rows=len(g), pm25_sources=int(g.pm25_source_id.nunique()),
                   cameras_without_pm25_source=int(g.pm25_source_id.isna().sum()),
                   temp_sources=int(g.temp_source_id.nunique()),
                   hours_with_mixed_values=dg.MetadataValue.json(mixed))


# ---------------------------------------------------------------- R2 lake bucket
def _r2_synced(layer: str) -> dg.AssetCheckResult:
    """Every local file of the layer is on R2 with the same md5; for silver/gold the manifest was written last."""
    if not r2.enabled():
        return _result(True, status=r2.skip_reason())
    pairs = lake_r2.expected_pairs(layer)
    remote = r2.list_keys()
    status = r2.remote_status(pairs, remote=remote)
    bad = {k: v for k, v in status.items() if v != "ok"}
    meta = {"files": len(pairs), "not_ok": len(bad), "examples": dg.MetadataValue.json(dict(list(bad.items())[:10]))}
    ok = not bad
    if layer in {"silver", "gold"} and not bad:
        man = remote.get(lake_r2.MANIFEST)
        newest = max(remote[k]["last_modified"] for _, k in pairs)
        ok = man is not None and man["last_modified"] >= newest
        meta["manifest_last"] = ok
    if layer == "bronze":
        stray = [k for k in remote if k.startswith("bronze/") and k.lower().endswith(".zip")]
        ok = ok and not stray
        meta["zip_in_bronze"] = len(stray)
    if layer == "silver_images":  # nothing but the valid images (a rejected one must never reach training)
        extra = set(k for k in remote if k.startswith("silver/images/")) - {k for _, k in pairs}
        ok = ok and not extra
        meta["unexpected_in_silver_images"] = dg.MetadataValue.json(sorted(extra)[:10])
    return _result(ok, **meta)


@dg.asset_check(asset="r2_lake_silver")
def r2_lake_silver_synced() -> dg.AssetCheckResult:
    return _r2_synced("silver")


@dg.asset_check(asset="r2_lake_gold")
def r2_lake_gold_synced() -> dg.AssetCheckResult:
    return _r2_synced("gold")


@dg.asset_check(asset="r2_bronze")
def r2_bronze_synced() -> dg.AssetCheckResult:
    """Every bronze file is on R2 (same md5) and bronze/ holds no zip."""
    return _r2_synced("bronze")


@dg.asset_check(asset="r2_images_bronze")
def r2_images_bronze_synced() -> dg.AssetCheckResult:
    """Every raw image under IMAGES_DIR is in bronze/images with the same md5."""
    return _r2_synced("bronze_images")


@dg.asset_check(asset="r2_images_silver")
def r2_images_silver_synced() -> dg.AssetCheckResult:
    """silver/images holds exactly the valid images of fact_image (same md5), nothing else."""
    return _r2_synced("silver_images")

CHECKS = [cctv_info_shape, cctv_images_complete, dim_camera_keys, dim_camera_admin_within, fact_image_keys,
          fact_image_valid_rate, fact_image_daylight_tz, fact_image_in_scrape_window, weather_hourly_complete,
          holiday_parsed, incident_keys, pcd_air_raw_complete, air_hourly_valid, air_station_enough_pm25,
          camera_air_station_keys, camera_air_station_coverage, bma_traffic_raw_complete, traffic_survey_valid,
          mart_traffic_validation_shares, mart_traffic_validation_matched, fact_detection_fake_contract,
          detection_ingest_complete, detection_ingest_delivered, detection_ingest_plausible, detection_box_consistent,
          mart_camera_hourly_has_counts, mart_camera_hourly_conserves, mart_district_daily_consistent,
          mart_incident_contract, gold_dim_camera_contract,
          r2_lake_silver_synced, r2_lake_gold_synced, r2_bronze_synced, r2_images_bronze_synced,
          r2_images_silver_synced]
