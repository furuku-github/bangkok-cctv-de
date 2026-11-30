#!/bin/sh
# Run the whole pipeline in order from the CLI (used by `make pipeline`, works on an empty data/).
# Runs are recorded in $DAGSTER_HOME, so they show up in the Dagster UI.
#   1. core_silver        course Drive -> images -> dim_camera -> fact_image (open_meteo needs dim_camera)
#   2. open_meteo_raw     one run per day partition of the scrape window (existing days are skipped)
#   3. full_pipeline      everything else: scrapers, silver, gold, publish (+ checks)
set -eu
M="-m defs.definitions"

echo "== 1/3 core_silver"
dagster job execute $M -j core_silver

echo "== 2/3 open_meteo_raw partitions"
for day in $(python -c "from datetime import timedelta; from src.config import scrape_window
s, e = scrape_window(); print(' '.join(str(s + timedelta(days=i)) for i in range((e - s).days + 1)))"); do
    echo "-- $day"
    dagster asset materialize $M --select open_meteo_raw --partition "$day"
done

echo "== 3/3 full_pipeline"
dagster job execute $M -j full_pipeline
echo "== done"
