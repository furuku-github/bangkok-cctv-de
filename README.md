# Bangkok CCTV · Data Engineering + dashboard repo

Dagster pipeline that turns Bangkok CCTV images plus five external sources (Open-Meteo weather, Bank of
Thailand holidays, Longdo Traffic incidents, Pollution Control Department air quality,
BMA junction traffic counts) into Bronze -> Silver -> Gold tables, serves them to the Streamlit dashboard
(`frontend/`) through a small read-only API, and shares them with the model repo through Cloudflare R2.
Schemas: `contracts/`.

**Current data (contract 0.4.0).** 100 cameras, 61,319 images from 25-31 Aug 2026, 06:00-21:00 (59,673 valid).
Vehicle counts and boxes come from the model repo's `rfdetr-l-bma-ext-ft@1024-v1` (688,514 boxes, every valid
image). Known limit: the model sometimes boxes one vehicle twice with two classes (mostly car + truck), so truck
counts run high (9 % of boxes vs 1.1 % in the BMA survey) until the model repo applies class-agnostic NMS.

## Architecture

```mermaid
flowchart LR
    CD[("Course Drive<br/>images zip · cctv_info.csv")]
    OM["Open-Meteo<br/>weather API"]
    BOT["Bank of Thailand<br/>holidays"]
    LD["Longdo Traffic<br/>incidents API"]
    PCD["PCD aqmthai<br/>air quality + rain"]
    BMA["BMA open data<br/>traffic counts"]

    subgraph DE["This repo · Docker Compose"]
        BR["Bronze<br/>data/raw/<br/>as received"]
        SV["Silver<br/>data/silver/<br/>clean · typed · checked"]
        GD["Gold<br/>data/gold/<br/>marts"]
        API["Image + gold API<br/>FastAPI · :8080"]
        FE["Dashboard<br/>Streamlit · :8501<br/>frontend/"]
    end

    subgraph SH["Cloudflare R2"]
        SS["lake: silver/<br/>dim_camera · fact_image · images"]
        DT["landing: detection/<br/>fact_detection · fact_detection_bbox"]
        GS["lake: gold/<br/>5 marts"]
    end

    ML["Model repo · DS<br/>train + inference"]

    CD & OM & BOT & LD & PCD & BMA --> BR
    BR -- "clean · gate" --> SV --> GD
    SV -- publish --> SS
    SS --> ML
    ML -- "counts + boxes" --> DT
    DT -- "pull (as received)" --> BR
    GD -- publish --> GS
    SS & GS -- "silver + gold (API_DATA_SOURCE=auto)" --> API
    SV & GD -. "without R2 keys" .-> API
    API --> FE
    SS -. "photos (presigned URL, loaded by the browser)" .-> FE
```

The model repo never imports this repo's code: the two meet only at R2, and every table that crosses it is
checked against `contracts/schemas.py`. The dashboard lives in `frontend/` but still reads data only through
the API (OpenAPI docs at <http://127.0.0.1:8080/api/v1/docs>), never `src/` or the parquet files directly.

### Dagster asset lineage

```mermaid
flowchart LR
    classDef bronze fill:#f3e3d3,stroke:#b07a46,color:#3b2a1a
    classDef silver fill:#e8eaed,stroke:#80868b,color:#202124
    classDef gold fill:#fdf1c7,stroke:#c99a06,color:#3d2f00
    classDef share fill:#e2f0e6,stroke:#3c8c55,color:#16351f
    classDef ext fill:#ffffff,stroke:#9aa0a6,stroke-dasharray:4 3,color:#3c4043

    course_drive_raw:::bronze --> cctv_info:::bronze
    course_drive_raw --> cctv_images:::bronze
    admin_boundary:::ext --> dim_camera:::silver
    cctv_info --> dim_camera
    cctv_images --> fact_image:::silver
    dim_camera --> fact_image
    dim_camera --> open_meteo_raw:::bronze
    open_meteo_raw --> weather_hourly:::silver
    bot_holiday_raw:::bronze --> holiday:::silver
    longdo_raw:::bronze --> incident:::silver
    admin_boundary --> incident
    pcd_air_raw:::bronze --> air_hourly:::silver
    air_hourly --> air_station:::silver
    weather_hourly --> air_station
    admin_boundary --> air_station
    air_station --> camera_air_station:::silver
    dim_camera --> camera_air_station
    fact_image --> fact_detection_fake:::silver

    fact_detection:::ext --> detection_ingest:::silver
    fact_image --> detection_ingest
    fact_detection --> detection_box_ingest:::silver
    detection_ingest --> detection_box_ingest
    fact_image --> detection_box_ingest
    dim_camera --> r2_lake_silver:::share
    fact_image --> r2_lake_silver
    detection_ingest --> r2_lake_silver
    detection_box_ingest --> r2_lake_silver

    dim_camera --> gold_marts
    fact_image --> gold_marts
    detection_ingest --> gold_marts
    fact_detection_fake --> gold_marts
    weather_hourly --> gold_marts
    incident --> gold_marts
    holiday --> gold_marts
    air_hourly --> gold_marts
    camera_air_station --> gold_marts
    bma_traffic_raw:::bronze --> traffic_survey:::silver
    traffic_survey --> gold_marts

    gold_marts:::gold --> gold_dim_camera:::gold
    gold_marts --> mart_camera_hourly:::gold
    gold_marts --> mart_district_daily:::gold
    gold_marts --> mart_incident:::gold
    gold_marts --> mart_traffic_validation:::gold
    mart_traffic_validation --> r2_lake_gold:::share
    gold_dim_camera --> r2_lake_gold:::share
    mart_camera_hourly --> r2_lake_gold
    mart_district_daily --> r2_lake_gold
    mart_incident --> r2_lake_gold
    r2_lake_silver --> r2_lake_gold
```

More diagrams (including how one row of `mart_camera_hourly` is joined): [`docs/architecture.md`](docs/architecture.md).

## Run with Docker (recommended)

Needs Docker Desktop (or Docker Engine + Compose v2.24 or newer), git, and about 5 GB of free disk space.

```bash
# 1. get the code
git clone https://github.com/furuku-github/bangkok-cctv-de.git
cd bangkok-cctv-de

# 2. settings: as copied, R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY are empty, so nothing is read from or
#    written to R2 (see "What a fresh run produces" below)
cp .env.example .env

# 3. Bangkok district boundaries (11 MB)
mkdir -p data/raw/reference
curl -L -o data/raw/reference/subdistricts.geojson \
  https://raw.githubusercontent.com/chingchai/OpenGISData-Thailand/master/subdistricts.geojson

# 4. build the images and start the containers (Dagster, API, dashboard)
docker compose up -d --build
docker compose ps                  # wait until `code` is healthy

# 5. run the whole pipeline (the first run also downloads 1.6 GB of images)
docker compose exec -T code sh scripts/run_pipeline.sh      # same as: make pipeline
```

Dagster UI: <http://127.0.0.1:8000> (local only, Dagster has no auth). Results: `data/silver/`, `data/gold/`.

### What a fresh run produces

| `.env` | Detections used by gold and the API | R2 |
|---|---|---|
| R2 keys empty (default) | `fact_detection_fake` (`fake-0.1`, contract-shaped random counts); the API has no boxes, every valid photo is `not_processed` | nothing read or written; every `r2_*` step logs one line and is skipped |
| key that can read the landing bucket and write the lake bucket | the model repo's latest delivery, after the gate | **`make pipeline` publishes silver, gold, bronze and images to the shared lake bucket**, overwriting files whose md5 differs |
| read-only key | the model repo's latest delivery | the `r2_*` steps fail with 403 (nothing is overwritten) |

Only the data owner should hold a key that can write the lake bucket. Re-running the scrapers fetches the sources
again into new `fetched=` partitions, so a fresh run can differ slightly if a source changed its history.
Set `REQUIRE_REAL_DETECTION=1` to stop instead of falling back to fake counts.

`make up` also starts the image + gold API (<http://127.0.0.1:8080/api/v1/docs>) and the
dashboard (<http://127.0.0.1:8501>). Without Docker: `make api` in one terminal, then `make frontend-venv`
once and `make frontend` in another.

| Task | Command | Make |
|---|---|---|
| Start (build if needed) | `docker compose up -d --build` | `make up` |
| Run everything | `docker compose exec -T code sh scripts/run_pipeline.sh` | `make pipeline` |
| New detections delivered | `docker compose exec -T code dagster job execute -m defs.definitions -j detection_update` | `make detection` |
| Rebuild gold and publish only | `docker compose exec -T code dagster job execute -m defs.definitions -j gold_and_share` | |
| Upload what is on disk to R2 | `docker compose exec -T code dagster job execute -m defs.definitions -j r2_upload` | `make r2-upload` |
| Check the R2 key (lists buckets, one put/delete under `_smoke/`) | | `make r2-check` |
| Status | `docker compose ps` | |
| Logs | `docker compose logs -f --tail=100` | `make logs` |
| Unit tests inside the image | `docker compose run --rm --no-deps code python -m pytest -q -p no:cacheprovider` | `make docker-test` |
| Shell in the container | `docker compose exec code bash` | |
| Apply code or `.env` changes | `docker compose up -d --build` | `make up` |
| Stop (keeps data and run history) | `docker compose down` | `make down` |
| Stop and delete the Dagster run history | `docker compose down -v` | |

Run everything in order with `make pipeline`, or from the UI (**Jobs**):

| Job | What it runs |
|---|---|
| `core_silver` | course Drive download, image extraction, `dim_camera`, `fact_image` |
| `open_meteo_days` | `open_meteo_raw`, one run per day (launch as a backfill over all partitions) |
| `full_pipeline` | everything else: BOT + Longdo + PCD + BMA scrapers, silver, gold, publish, all checks |
| `detection_update` | the model repo delivered: `detection_ingest` (the gate), `detection_box_ingest`, gold, publish silver + gold + bronze to R2 |
| `gold_and_share` | same, plus `fact_detection_fake`, from the current silver; no scraping |
| `r2_upload` | upload only: silver, gold, bronze, raw images and valid images to the lake bucket |

`open_meteo_raw` has its own job because it is partitioned by day: each run needs a date and fetches one day,
while the other assets have no date and run once for the whole dataset. Running them together would repeat the
image checks for every day. It also needs `dim_camera` (camera coordinates), so it runs after `core_silver`.
There are no schedules: the data window is fixed (25-31 Aug 2026), so re-running on a timer adds nothing.

Five containers: `code` (gRPC code location, where runs execute), `webserver`, `daemon` and `api` share one image;
`frontend` has its own (`frontend/Dockerfile`). Only 127.0.0.1 ports are published: 8000 Dagster, 8080 API,
8501 dashboard. `./data` is bind-mounted (read-only for `api` and `frontend`); Dagster run history lives in the `dagster_home` volume
(SQLite, no Postgres). `make down` stops it; `make docker-test` runs the tests inside the image.
Python packages are pinned by `requirements.lock` (`make lock` refreshes it from `.venv`).

## Run locally without Docker

```bash
make venv                      # Python 3.12 venv + requirements
cp .env.example .env
make ingest                    # ~1.6 GB: Drive zip -> data/raw/course/, extract -> data/raw/images/
make test
make dev                       # dagster dev, UI on http://127.0.0.1:8000 (stop Docker first: same port)
```

Without Dagster, every step runs as a plain module: `make silver`, `make gold`, `make boxes`, `make publish`
(silver + gold + contract docs to R2), or e.g. `python -m src.dim_camera`.

## Layout

| Path | What |
|---|---|
| `src/` | pure functions, one module per silver table (`dim_camera`, `image_metadata` -> `fact_image`, `weather`, `holiday`, `incident`, `air`, `traffic`, `detection`, `detection_box`), `lake_r2` (publish), `serving` (API lookups) |
| `api/` | FastAPI app (thin layer over `src/serving.py`) |
| `frontend/` | Streamlit dashboard (`app.py`, `dashboard/views/`), own `requirements.txt` and `Dockerfile`; reads gold and photos from the API |
| `scrapers/` | one file per source: fetch -> write-once bronze (`course_dataset`, `open_meteo`, `bot_holiday`, `longdo`, `pcd_air`, `bma_traffic`) |
| `defs/` | Dagster assets (thin wrappers), asset checks, `definitions.py` |
| `contracts/` | shared table contracts (pandera `schemas.py` + docs for the model repo and the dashboard) |
| `tests/` | `pytest` unit tests on synthetic data |

Scrape window = `SCRAPE_START`..`SCRAPE_END` (image dates ±1 day). The `fact_image_in_scrape_window`
check fails if new images fall outside it.

Course dataset: `course_drive_raw` downloads the public Drive folder once (skipped if any
`data/raw/course/fetched=*/` already has the file; if Drive says "too many downloads", drop the zip and csv
into `data/raw/course/fetched=<today>/` by hand). `cctv_info` and `cctv_images` then install the csv and
extract the zip; both are idempotent.

## Dashboard (`frontend/`)

Streamlit app, Thai/English, one opening page (camera photos with boxes) and four stories (where and when, weekday
vs weekend, road groups, traffic vs PM2.5); the story outline is in `docs/storytelling_th.md`.

| Variable | Default | Meaning |
|---|---|---|
| `GOLD_SOURCE` | `api` | `api` = `GET /api/v1/gold/manifest` · `local` = read `$DATA_DIR/gold` (also the fallback when the API fails, shown as a sidebar warning) |
| `IMAGE_SOURCE` | `api` | `api` = photos + boxes from the API · `local` = `$DATA_DIR/raw/images`, no boxes except `frontend/fixtures/` |
| `API_BASE_URL` | `http://127.0.0.1:8080` | `http://api:8080` inside Docker Compose |
| `API_KEY` | – | sent as `X-API-Key` when the API sets one |
| `DATA_DIR`, `GOLD_DIR`, `IMAGES_DIR` | `data`, `$DATA_DIR/gold`, `$DATA_DIR/raw/images` | same meaning as in the pipeline |

The API builds the URLs it returns from `API_PUBLIC_BASE_URL` (Compose sets `http://127.0.0.1:8080`), because the
browser opens them; the dashboard fetches gold files through its own `API_BASE_URL`.
`tests/test_api.py::test_frontend_contract` lists the response fields the dashboard reads.

## Sharing with the team (Cloudflare R2)

Teammates never touch this repo's `data/`. `r2_lake_silver` and `r2_lake_gold` validate the contract tables
against `contracts/schemas.py`, upload them (plus the contract docs) to the lake bucket with Content-MD5, and write
`_manifest.json` last; the checks compare md5 on R2 with the local files. The model repo writes
`detection/fact_detection.parquet` and `detection/fact_detection_bbox.parquet` to the landing bucket, which this
repo only reads. `detection_ingest` pulls the counts, keeps a bronze copy, converts image file names to `image_id`,
and writes silver `fact_detection` only if the file passes the contract, has no unknown ids or `fake-` versions, and
lacks at most `DETECTION_MAX_MISSING_PCT` (0.5 %) of the valid images. A rejected file stops the run before gold,
so nothing is published. `detection_box_ingest` runs after it and builds silver `fact_detection_box` (served by the
API) from `fact_detection_bbox.parquet`, checked against the counts the gate accepted: only that model version is
kept, every image's boxes must match its counts, and the step fails rather than keep boxes that no longer match gold.
`r2_lake_silver` waits for both, so R2 never mixes two model runs. Until the first delivery `fact_detection_fake`
provides contract-shaped fake counts; `REQUIRE_REAL_DETECTION=1` forbids that. See `contracts/README.md`.

The API (`api/app.py`; endpoints in `/api/v1/docs`, the fields the dashboard relies on in `tests/test_api.py`) serves
what was published: with R2 configured (`API_DATA_SOURCE=auto`, the default) it reads `_manifest.json` on the lake
bucket every `API_R2_CHECK_S` (60 s), downloads gold and silver `fact_image` / `fact_detection_box` whose md5 changed
into `API_CACHE_DIR`, and checks each download against the manifest. Without R2 keys, or with
`API_DATA_SOURCE=local`, it reads `$DATA_DIR` instead. If a refresh or reload fails (R2 down, publish half-way) it
keeps serving the previous data; with `r2` and no cached copy yet (first start offline) it does not start.
`/healthz` shows the source in use. Photo URLs are presigned R2 links (6 h),
or `R2_PUBLIC_BASE_URL` when the bucket has a public domain; without R2 the API serves the JPEG itself.
`API_KEY` (optional) makes every `/api/v1` call need the `X-API-Key` header.

## AI assistance

Parts of this repository (code, tests and documentation) were written with the help of Claude (Anthropic).
