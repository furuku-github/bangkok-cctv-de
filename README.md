# Bangkok CCTV · Data Engineering repo

Dagster pipeline that turns Bangkok CCTV images plus five external sources (Open-Meteo weather, Bank of
Thailand holidays, Longdo Traffic incidents, Pollution Control Department air quality,
BMA junction traffic counts) into Bronze -> Silver -> Gold tables, and shares them with the
model and frontend repos through a Google Drive folder. Schemas: `contracts/`.

## Architecture

```mermaid
flowchart LR
    CD[("Course Drive<br/>images zip · cctv_info.csv")]
    OM["Open-Meteo<br/>weather API"]
    BOT["Bank of Thailand<br/>holidays"]
    LD["Longdo Traffic<br/>incidents API"]
    PCD["PCD aqmthai<br/>air quality + rain"]
    BMA["BMA open data<br/>traffic counts"]

    subgraph DE["DE repo (this repo) · Dagster in Docker Compose"]
        BR["Bronze<br/>data/raw/<br/>as received"]
        SV["Silver<br/>data/silver/<br/>clean · typed · checked"]
        GD["Gold<br/>data/gold/<br/>marts"]
    end

    subgraph SH["Shared Google Drive folder · CCTV_share/"]
        SS["silver/<br/>dim_camera · fact_image"]
        DT["detection/<br/>fact_detection"]
        GS["gold/<br/>5 marts"]
    end

    ML["Model repo · DS<br/>train + inference"]
    FE["Frontend repo<br/>dashboard"]

    CD & OM & BOT & LD & PCD & BMA --> BR
    BR --> SV --> GD
    SV -- publish --> SS
    SS --> ML
    ML -- "vehicle counts" --> DT
    DT -- "pull + validate" --> GD
    GD -- publish --> GS
    GS --> FE
```

The three repos never import each other's code: they meet only at the Drive folder, and every table that
crosses it is checked against `contracts/schemas.py`.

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

    dim_camera --> publish_share_silver:::share
    fact_image --> publish_share_silver
    publish_share_silver --> fact_detection:::ext
    fact_detection --> detection_ingest:::silver
    fact_image --> detection_ingest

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
    mart_traffic_validation --> publish_share_gold:::share
    gold_dim_camera --> publish_share_gold:::share
    mart_camera_hourly --> publish_share_gold
    mart_district_daily --> publish_share_gold
    mart_incident --> publish_share_gold
    publish_share_silver --> publish_share_gold
```

More diagrams (including how one row of `mart_camera_hourly` is joined): [`docs/architecture.md`](docs/architecture.md).

## Run with Docker (recommended)

Needs Docker Desktop (or Docker Engine + Compose v2.24 or newer), git, and about 5 GB of free disk space.

```bash
# 1. get the code
git clone https://github.com/furuku-github/bangkok-cctv-de.git
cd bangkok-cctv-de

# 2. settings: leave SHARE_DRIVE_FOLDER_ID empty to run locally, without Google Drive
cp .env.example .env

# 3. Bangkok district boundaries (11 MB)
mkdir -p data/raw/reference secrets
curl -L -o data/raw/reference/subdistricts.geojson \
  https://raw.githubusercontent.com/chingchai/OpenGISData-Thailand/master/subdistricts.geojson

# 4. build the image and start the three containers
docker compose up -d --build
docker compose ps                  # wait until `code` is healthy

# 5. run the whole pipeline (the first run also downloads 1.6 GB of images)
docker compose exec -T code sh scripts/run_pipeline.sh      # same as: make pipeline
```

Dagster UI: <http://127.0.0.1:8000> (local only, Dagster has no auth). Results: `data/silver/`, `data/gold/`.

> With `GDRIVE_SA_KEY` and `SHARE_DRIVE_FOLDER_ID` set in `.env`, the pipeline also **publishes to the shared
> Drive folder**. Leave `SHARE_DRIVE_FOLDER_ID` empty unless you mean to do that.

| Task | Command | Make |
|---|---|---|
| Start (build if needed) | `docker compose up -d --build` | `make up` |
| Run everything | `docker compose exec -T code sh scripts/run_pipeline.sh` | `make pipeline` |
| New detections delivered | `docker compose exec -T code dagster job execute -m defs.definitions -j detection_update` | `make detection` |
| Rebuild gold and publish only | `docker compose exec -T code dagster job execute -m defs.definitions -j gold_and_share` | |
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
| `detection_update` | the model repo delivered: `detection_ingest` (checks the file), gold, publish gold |
| `gold_and_share` | detections, gold and publish (silver + gold) from the current silver, no scraping |

`open_meteo_raw` has its own job because it is partitioned by day: each run needs a date and fetches one day,
while the other assets have no date and run once for the whole dataset. Running them together would repeat the
image checks for every day. It also needs `dim_camera` (camera coordinates), so it runs after `core_silver`.
There are no schedules: the data window is fixed (25-31 Aug 2026), so re-running on a timer adds nothing.

Three containers share one image: `code` (gRPC code location, where runs execute), `webserver`, `daemon`.
`./data` and `./secrets` (read-only) are bind-mounted; Dagster run history lives in the `dagster_home` volume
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

Without Dagster, every step runs as a plain module: `make silver`, `make gold`, `make publish`, or e.g.
`python -m src.dim_camera`.

## Layout

| Path | What |
|---|---|
| `src/` | pure functions, one module per silver table (`dim_camera`, `image_metadata` -> `fact_image`, `weather`, `holiday`, `incident`, `air`, `traffic`, `detection`) |
| `scrapers/` | one file per source: fetch -> write-once bronze (`course_dataset`, `open_meteo`, `bot_holiday`, `longdo`, `pcd_air`, `bma_traffic`) |
| `defs/` | Dagster assets (thin wrappers), asset checks, `definitions.py` |
| `contracts/` | shared table contracts (pandera `schemas.py` + docs for the model and frontend repos) |
| `tests/` | `pytest` unit tests on synthetic data |

Scrape window = `SCRAPE_START`..`SCRAPE_END` (image dates ±1 day). The `fact_image_in_scrape_window`
check fails if new images fall outside it.

Course dataset: `course_drive_raw` downloads the public Drive folder once (skipped if any
`data/raw/course/fetched=*/` already has the file; if Drive says "too many downloads", drop the zip and csv
into `data/raw/course/fetched=<today>/` by hand). `cctv_info` and `cctv_images` then install the csv and
extract the zip; both are idempotent.

## Sharing with the team (Google Drive)

Teammates never touch this repo's `data/`. `publish_share_silver` validates `dim_camera` and `fact_image`
against `contracts/schemas.py`, writes them plus the contract docs to `$SHARE_DIR` (default `data/share`), and,
when `GDRIVE_SA_KEY` and `SHARE_DRIVE_FOLDER_ID` are set, pushes each file to the same path in Pond's Drive
folder through a service account, then checks md5 on Drive. A service account cannot create files in a
personal Drive, so each path needs a placeholder uploaded once by hand (`python -m src.gdrive status` lists
missing ones). The model repo writes `detection/fact_detection.parquet` there. `detection_ingest`
pulls it, keeps a bronze copy, converts image file names to `image_id`, and writes silver `fact_detection` only if
the file passes the contract, has no unknown ids or `fake-` versions, and lacks at most `DETECTION_MAX_MISSING_PCT`
(0.5 %) of the valid images. A rejected file stops the run before gold, so nothing is published. Until the first
delivery `fact_detection_fake` provides contract-shaped fake counts; `REQUIRE_REAL_DETECTION=1` forbids that.
See `contracts/README.md`.

## AI assistance

Parts of this repository (code, tests and documentation) were written with the help of Claude (Anthropic).
