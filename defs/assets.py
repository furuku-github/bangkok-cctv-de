"""Dagster assets: thin wrappers around src/ and scrapers/. No business logic here."""

from datetime import date, timedelta

import dagster as dg
import pandas as pd

from scrapers import bma_traffic as bma_scraper
from scrapers import bot_holiday as bot_scraper
from scrapers import admin_boundary as scraper_admin_boundary
from scrapers import course_dataset
from scrapers import longdo as longdo_scraper
from scrapers import open_meteo as open_meteo_scraper
from scrapers import pcd_air as pcd_scraper
from src import air, config, detection, detection_box, dim_camera as dim_camera_mod, holiday as holiday_mod
from src import fake_detection, gold, image_metadata, incident as incident_mod, lake_r2, traffic, weather

# ---------------------------------------------------------------- external (given, read-only) inputs
fact_detection = dg.AssetSpec("fact_detection", group_name="r2",
                              description="Written by the model repo to $R2_LANDING_BUCKET/detection/: "
                                          "fact_detection.parquet + fact_detection_bbox.parquet "
                                          "(contract: contracts/fact_detection.md)",
                              deps=["r2_lake_silver"])

EXTERNAL = [fact_detection]


def _meta(df: pd.DataFrame, path) -> dict:
    return {"rows": len(df), "path": dg.MetadataValue.path(str(path)),
            "preview": dg.MetadataValue.md(f"```\n{df.head(5).to_string(index=False)}\n```")}


# ---------------------------------------------------------------- bronze: course dataset (Google Drive)
@dg.asset(group_name="bronze_course", kinds={"gdrive", "zip"},
          description="Course Drive folder as received -> $DATA_DIR/raw/course/fetched=YYYY-MM-DD/ "
                      "(skipped when already downloaded)")
def course_drive_raw() -> dg.MaterializeResult:
    files = course_dataset.download()
    return dg.MaterializeResult(metadata={
        name: dg.MetadataValue.path(str(path)) for name, path in files.items()} | {
        "zip_mb": round(files[course_dataset.ZIP_NAME].stat().st_size / 1e6, 1)})


@dg.asset(group_name="bronze_course", deps=["course_drive_raw"], kinds={"csv"},
          description="Course camera list, copied write-once to $DATA_DIR/raw/reference/cctv_info.csv")
def cctv_info() -> dg.MaterializeResult:
    src = course_dataset.find_existing(course_dataset.CSV_NAME)
    written = course_dataset.install_reference_csv(src)
    return dg.MaterializeResult(metadata={"written": written, "source": dg.MetadataValue.path(str(src))})


@dg.asset(group_name="bronze_course", deps=["course_drive_raw"], kinds={"zip", "jpeg"},
          description="CCTV JPEGs extracted to $IMAGES_DIR/<camera_id>/ (resumable, existing files kept)")
def cctv_images() -> dg.MaterializeResult:
    stats = course_dataset.extract_images(course_dataset.find_existing(course_dataset.ZIP_NAME))
    return dg.MaterializeResult(metadata={**stats, "dir": dg.MetadataValue.path(str(config.images_dir()))})


@dg.asset(group_name="bronze_reference", kinds={"geojson"},
          description="Subdistrict polygons (chingchai/OpenGISData-Thailand, pinned commit, md5-checked) -> "
                      "$DATA_DIR/raw/reference/subdistricts.geojson; skipped when already there")
def admin_boundary(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    got = scraper_admin_boundary.download()
    if not got["md5_ok"]:
        context.log.warning(f"{got['path']} is not the pinned version ({scraper_admin_boundary.MD5}); "
                            "results may differ from the published ones")
    return dg.MaterializeResult(metadata={"path": dg.MetadataValue.path(str(got["path"])),
                                          "downloaded": got["downloaded"], "md5_ok": got["md5_ok"],
                                          "source": scraper_admin_boundary.URL})


# ---------------------------------------------------------------- silver: core
@dg.asset(group_name="silver", deps=["cctv_info", "admin_boundary"], kinds={"pandas", "parquet"})
def dim_camera() -> dg.MaterializeResult:
    df = dim_camera_mod.run()
    return dg.MaterializeResult(metadata={**_meta(df, config.silver_path("dim_camera")),
                                          "sites": df.site_id.nunique(), "khet": df.khet_th.nunique()})


@dg.asset(group_name="silver", deps=["cctv_images", "dim_camera"], kinds={"pandas", "parquet"})
def fact_image() -> dg.MaterializeResult:
    df = image_metadata.run()
    profile = config.silver_path("fact_image").with_suffix(".profile.txt")
    return dg.MaterializeResult(metadata={
        **_meta(df, config.silver_path("fact_image")),
        "valid_pct": float(df.is_valid.mean() * 100) if len(df) else 0.0,
        "first_capture": str(df.captured_at.min()), "last_capture": str(df.captured_at.max()),
        "profile": dg.MetadataValue.md(f"```\n{profile.read_text(encoding='utf-8')}\n```"),
    })


# ---------------------------------------------------------------- detection (model repo, R2 landing bucket)
@dg.asset(group_name="silver", deps=["fact_image"], kinds={"pandas", "parquet"},
          description="Contract-shaped fake detections (model_version fake-0.1) until the model repo delivers")
def fact_detection_fake() -> dg.MaterializeResult:
    df = fake_detection.run()
    return dg.MaterializeResult(metadata=_meta(df, config.silver_path("fact_detection_fake")))


@dg.asset(group_name="silver", deps=["fact_image", fact_detection], kinds={"s3", "parquet"},
          description="Pull the model repo's fact_detection from the R2 landing bucket, keep a bronze "
                      "copy, convert file names to image_id and "
                      "write silver fact_detection only if every valid image is covered (DETECTION_MAX_MISSING_PCT)")
def detection_ingest(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    report = detection.run()
    if report is None:
        context.log.warning("no delivery yet: gold will use fact_detection_fake")
        return dg.MaterializeResult(metadata={"delivered": False})
    for w in report.warnings:
        context.log.warning(w)
    return dg.MaterializeResult(metadata={"delivered": True, **report.metrics,
                                          "warnings": dg.MetadataValue.json(report.warnings)})


@dg.asset(group_name="silver", deps=["fact_image", fact_detection, "detection_ingest"], kinds={"s3", "parquet"},
          description="Boxes of the model run gold uses ($R2_LANDING_BUCKET/detection/fact_detection_bbox.parquet, "
                      "checked against the counts detection_ingest accepted) -> bronze copy -> silver "
                      "fact_detection_box, for the image API. Fails instead of keeping boxes that no longer match")
def detection_box_ingest(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    meta = detection_box.run()
    if meta is None:
        context.log.warning("R2 not configured or no box file in the landing bucket: silver left as it is")
        return dg.MaterializeResult(metadata={"delivered": False})
    return dg.MaterializeResult(metadata={"delivered": True, **meta})


# ---------------------------------------------------------------- gold
GOLD_SPECS = [dg.AssetSpec(f"gold_{name}" if name == "dim_camera" else name, group_name="gold",
                           kinds={"pandas", "parquet"},
                           deps=["dim_camera", "fact_image", "detection_ingest", "fact_detection_fake",
                                 "weather_hourly", "incident", "holiday", "air_hourly", "camera_air_station",
                                 "traffic_survey"])
              for name in gold.MARTS]


@dg.multi_asset(specs=GOLD_SPECS, can_subset=False,
                description="Gold marts (contracts/gold.md). Uses silver fact_detection (real) when present, "
                            "otherwise fact_detection_fake")
def gold_marts(context: dg.AssetExecutionContext):
    real = detection.read_silver()
    fake = pd.read_parquet(config.silver_path("fact_detection_fake"))
    det = gold.pick_detection(real, fake, gold.model_version())
    source = str(det.model_version.iloc[0]) if len(det) else "none"
    context.log.info(f"gold built from detections model_version={source}")
    for name, df in gold.run(det).items():
        key = f"gold_{name}" if name == "dim_camera" else name
        yield dg.MaterializeResult(asset_key=key, metadata={**_meta(df, config.gold_path(name)),
                                                            "detection_model_version": source})


# ---------------------------------------------------------------- bronze: scrapers
_start, _end = config.scrape_window()
scrape_days = dg.DailyPartitionsDefinition(start_date=_start.isoformat(),
                                           end_date=(_end + timedelta(days=1)).isoformat(),
                                           timezone=config.TZ)


@dg.asset(group_name="bronze_scrape", partitions_def=scrape_days, deps=["dim_camera"],
          kinds={"api", "json"})
def open_meteo_raw(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    day = date.fromisoformat(context.partition_key)
    cams = pd.read_parquet(config.silver_path("dim_camera"))
    path = open_meteo_scraper.scrape(day, cams)
    return dg.MaterializeResult(metadata={"path": dg.MetadataValue.path(str(path))})


@dg.asset(group_name="bronze_scrape", kinds={"scrape", "html"})
def bot_holiday_raw() -> dg.MaterializeResult:
    path = bot_scraper.scrape()
    return dg.MaterializeResult(metadata={"path": dg.MetadataValue.path(str(path))})


@dg.asset(group_name="bronze_scrape", kinds={"scrape", "json"})
def longdo_raw() -> dg.MaterializeResult:
    since, until = config.scrape_window()
    paths = longdo_scraper.scrape(since, until)
    return dg.MaterializeResult(metadata={"pages": len(paths),
                                          "dir": dg.MetadataValue.path(str(paths[0].parent) if paths else "-")})


@dg.asset(group_name="bronze_scrape", kinds={"api", "json"},
          description="PCD hourly air quality + rain, 1 request per Bangkok station -> "
                      "$DATA_DIR/raw/pcd_air/fetched=YYYY-MM-DD/ (skipped when already fetched today)")
def pcd_air_raw() -> dg.MaterializeResult:
    path = pcd_scraper.scrape(*config.scrape_window())
    return dg.MaterializeResult(metadata={"dir": dg.MetadataValue.path(str(path)),
                                          "stations": len(list(path.glob("station_*.json")))})


@dg.asset(group_name="bronze_scrape", kinds={"api", "csv"},
          description="BMA junction traffic counts (CKAN open data), every month listed -> "
                      "$DATA_DIR/raw/bma_traffic/fetched=YYYY-MM-DD/")
def bma_traffic_raw() -> dg.MaterializeResult:
    path = bma_scraper.scrape()
    return dg.MaterializeResult(metadata={"dir": dg.MetadataValue.path(str(path)),
                                          "csv_files": len(list(path.glob("*.csv")))})


# ---------------------------------------------------------------- silver: external sources
@dg.asset(group_name="silver", deps=["open_meteo_raw"], kinds={"pandas", "parquet"})
def weather_hourly() -> dg.MaterializeResult:
    df = weather.run()
    return dg.MaterializeResult(metadata=_meta(df, config.silver_path("weather_hourly")))


@dg.asset(group_name="silver", deps=["bot_holiday_raw"], kinds={"pandas", "parquet"})
def holiday() -> dg.MaterializeResult:
    df = holiday_mod.run()
    return dg.MaterializeResult(metadata=_meta(df, config.silver_path("holiday")))


@dg.asset(group_name="silver", deps=["longdo_raw", "admin_boundary"], kinds={"pandas", "parquet"})
def incident() -> dg.MaterializeResult:
    df = incident_mod.run()
    return dg.MaterializeResult(metadata={**_meta(df, config.silver_path("incident")),
                                          "by_category": dg.MetadataValue.json(
                                              df.category.value_counts().to_dict())})


@dg.asset(group_name="silver", deps=["pcd_air_raw"], kinds={"pandas", "parquet"})
def air_hourly() -> dg.MaterializeResult:
    df = air.run_hourly()
    return dg.MaterializeResult(metadata=_meta(df, config.silver_path("air_hourly")))


@dg.asset(group_name="silver", deps=["pcd_air_raw", "air_hourly", "weather_hourly", "admin_boundary"],
          kinds={"pandas", "parquet"})
def air_station() -> dg.MaterializeResult:
    df = air.run_station()
    rain = air.rain_vs_open_meteo(pd.read_parquet(config.silver_path("air_hourly")), df,
                                  pd.read_parquet(config.silver_path("weather_hourly")))
    return dg.MaterializeResult(metadata={
        **_meta(df, config.silver_path("air_station")), "rain_vs_open_meteo": dg.MetadataValue.json(rain),
        "bad_coordinates": dg.MetadataValue.json(df.loc[df.lat.isna(), "station_code"].tolist())})


@dg.asset(group_name="silver", deps=["dim_camera", "air_station"], kinds={"pandas", "parquet"},
          description="Nearest usable PM2.5 station and rain gauge per camera")
def camera_air_station() -> dg.MaterializeResult:
    df = air.run_camera_station()
    return dg.MaterializeResult(metadata=_meta(df, config.silver_path("camera_air_station")))


@dg.asset(group_name="silver", deps=["bma_traffic_raw"], kinds={"pandas", "parquet"})
def traffic_survey() -> dg.MaterializeResult:
    df = traffic.run()
    return dg.MaterializeResult(metadata={**_meta(df, config.silver_path("traffic_survey")),
                                          "months": dg.MetadataValue.json(sorted(df.source_month.unique().tolist())),
                                          "junctions": int(df.crossroads.nunique())})


# ---------------------------------------------------------------- R2 lake bucket (shared layer + backup)
def _r2_result(context: dg.AssetExecutionContext, meta: dict) -> dg.MaterializeResult:
    if "skipped" in meta:
        context.log.info(meta["skipped"])
    return dg.MaterializeResult(metadata=meta)


@dg.asset(group_name="r2", deps=["dim_camera", "fact_image", "detection_ingest", "detection_box_ingest"],
          kinds={"s3", "parquet"},
          description="Validate contract tables, upload contracts/ + every data/silver/*.parquet to "
                      "$R2_LAKE_BUCKET/silver, then _manifest.json (skipped when R2 is not configured)")
def r2_lake_silver(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    return _r2_result(context, lake_r2.publish_silver())


@dg.asset(group_name="r2", deps=[*[s.key for s in GOLD_SPECS], "r2_lake_silver"], kinds={"s3", "parquet"},
          description="Validate gold marts, upload every data/gold/*.parquet to $R2_LAKE_BUCKET/gold, then "
                      "_manifest.json with detection_model_version (the frontend reads gold from here)")
def r2_lake_gold(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    return _r2_result(context, lake_r2.publish_gold())


@dg.asset(group_name="r2", kinds={"s3"},
          deps=["course_drive_raw", "cctv_info", "open_meteo_raw", "bot_holiday_raw", "longdo_raw", "pcd_air_raw",
                "bma_traffic_raw", "detection_ingest", "detection_box_ingest", "admin_boundary"],
          description="Back up data/raw/ to $R2_LAKE_BUCKET/bronze (no images, no zip); write-once, "
                      "files already there are not uploaded again")
def r2_bronze(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    return _r2_result(context, lake_r2.publish_bronze())


@dg.asset(group_name="r2", deps=["cctv_images"], kinds={"s3", "jpeg"},
          description="Every raw image as received -> $R2_LAKE_BUCKET/bronze/images/<camera>/<file name> "
                      "(rejected ones too); write-once, files already there are not uploaded again")
def r2_images_bronze(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    return _r2_result(context, lake_r2.publish_bronze_images())


@dg.asset(group_name="r2", deps=["fact_image", "r2_images_bronze"], kinds={"s3", "jpeg"},
          description="Clean image set for training and the image API: only fact_image.is_valid -> "
                      "$R2_LAKE_BUCKET/silver/images/<camera_id>/<image_id>.jpg, copied inside R2 from bronze")
def r2_images_silver(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    return _r2_result(context, lake_r2.publish_silver_images())

ASSETS = [admin_boundary, course_drive_raw, cctv_info, cctv_images, dim_camera, fact_image, fact_detection_fake,
          detection_ingest, detection_box_ingest,
          open_meteo_raw, bot_holiday_raw, longdo_raw, pcd_air_raw, bma_traffic_raw, weather_hourly, holiday, incident, air_hourly,
          air_station, camera_air_station, traffic_survey, gold_marts,
          r2_lake_silver, r2_lake_gold, r2_bronze,
          r2_images_bronze, r2_images_silver]
