"""Dagster entry point:  dagster dev -m defs.definitions   (or docker compose up)

Jobs
- full_pipeline   everything except the per-day open_meteo_raw partitions: course download -> silver ->
                  scrapers (BOT, Longdo) -> gold -> publish. Those runs need a date and fetch
                  one day each, the other assets run once, so on a fresh machine run `open_meteo_raw` for every
                  day first (UI: asset -> Materialize -> all partitions; CLI: `make pipeline` does it all).
- core_silver     boundary + course download -> dim_camera -> fact_image
- gold_and_share  pull detections, gold marts from current silver, publish silver + gold to R2
- detection_update the model repo delivered: detection_ingest (gate) + detection_box_ingest (boxes for the
                  image API) -> gold -> publish silver (new detections, contracts) + gold + bronze to R2
- open_meteo_days one run per day partition of open_meteo_raw (launch as a backfill)
- r2_upload       lake -> R2 only (silver, gold, bronze, raw images -> bronze, valid images -> silver) from
                  what is already on disk; skipped without R2 env
No schedules: the data window is fixed (25-31 Aug 2026), so re-running on a timer adds nothing.
"""
import dagster as dg

from defs.assets import ASSETS, EXTERNAL
from defs.checks import CHECKS

core_job = dg.define_asset_job(
    "core_silver",
    selection=dg.AssetSelection.assets("admin_boundary", "course_drive_raw", "cctv_info", "cctv_images", "dim_camera",
                                       "fact_image"),
)

gold_share_job = dg.define_asset_job(
    "gold_and_share",
    selection=dg.AssetSelection.assets("fact_detection_fake", "detection_ingest", "detection_box_ingest",
                                       "r2_lake_silver", "r2_lake_gold", "r2_bronze")
    | dg.AssetSelection.groups("gold"),
)

detection_job = dg.define_asset_job(
    "detection_update",
    selection=dg.AssetSelection.assets("detection_ingest", "detection_box_ingest", "r2_lake_silver", "r2_lake_gold",
                                       "r2_bronze")
    | dg.AssetSelection.groups("gold"),
)

full_job = dg.define_asset_job(
    "full_pipeline",
    selection=dg.AssetSelection.all() - dg.AssetSelection.assets("open_meteo_raw"),
)

r2_job = dg.define_asset_job("r2_upload", selection=dg.AssetSelection.groups("r2"))

open_meteo_job = dg.define_asset_job("open_meteo_days", selection=dg.AssetSelection.assets("open_meteo_raw"))

defs = dg.Definitions(assets=[*EXTERNAL, *ASSETS], asset_checks=CHECKS,
                      jobs=[full_job, core_job, gold_share_job, detection_job, open_meteo_job, r2_job])
