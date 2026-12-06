PY ?= .venv/bin/python
# Local only by default. Set to a Tailscale IP only for a demo; never 0.0.0.0 on a public network.
DAGSTER_HOST ?= 127.0.0.1
export PYTHONPATH := $(CURDIR)
# DAGSTER_HOME must be absolute, so it is set here rather than in .env
export DAGSTER_HOME := $(CURDIR)/.dagster_home

.PHONY: frontend frontend-venv api boxes r2-check r2-upload venv test dev up down logs pipeline detection pipeline-local docker-test lock ingest fake_detection gold publish dim_camera fact_image scrape silver clean-silver

venv:
	python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt

test:
	$(PY) -m pytest -q

dev:            ## Dagster UI on :8000 (local only, never public)
	mkdir -p .dagster_home && set -a && . ./.env && set +a && \
	.venv/bin/dagster dev -m defs.definitions -h $(DAGSTER_HOST) -p 8000

up:             ## Docker Compose: Dagster :8000, API :8080, dashboard :8501 (all 127.0.0.1)
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

pipeline:       ## run everything in order inside the running Docker stack (make up first)
	docker compose exec -T code sh scripts/run_pipeline.sh

detection:      ## the model repo delivered: check it, rebuild gold, publish gold (Docker stack must be up)
	docker compose exec -T code dagster job execute -m defs.definitions -j detection_update

pipeline-local: ## same, without Docker (uses .venv and .dagster_home)
	set -a && . ./.env && set +a && PATH=$(CURDIR)/.venv/bin:$$PATH sh scripts/run_pipeline.sh

r2-check:       ## R2: list both buckets, put/delete one object in lake/_smoke/ (never writes landing, never prints keys)
	set -a && . ./.env && set +a && $(PY) scripts/r2_smoke.py

r2-upload:      ## R2: upload silver, gold, bronze (+ raw images) and valid images -> silver/images (Dagster job r2_upload)
	mkdir -p .dagster_home && set -a && . ./.env && set +a && .venv/bin/dagster job execute -m defs.definitions -j r2_upload

docker-test:    ## run the test suite inside the image
	docker compose run --rm --no-deps code python -m pytest -q -p no:cacheprovider

lock:           ## refresh requirements.lock (pins used by the Docker image) from the dev venv
	.venv/bin/pip freeze --exclude-editable > requirements.lock

ingest:         ## subdistrict boundaries + course Drive folder -> data/raw/reference, data/raw/course, data/raw/images
	set -a && . ./.env && set +a && $(PY) -m scrapers.admin_boundary && $(PY) -m scrapers.course_dataset

dim_camera: ingest
	set -a && . ./.env && set +a && $(PY) -m src.dim_camera

fact_image: dim_camera
	set -a && . ./.env && set +a && $(PY) -m src.image_metadata

scrape: dim_camera
	set -a && . ./.env && set +a && $(PY) -m scrapers.open_meteo && $(PY) -m scrapers.bot_holiday && $(PY) -m scrapers.longdo && $(PY) -m scrapers.pcd_air && $(PY) -m scrapers.bma_traffic

silver: fact_image scrape
	set -a && . ./.env && set +a && $(PY) -m src.weather && $(PY) -m src.holiday && $(PY) -m src.incident && $(PY) -m src.air && $(PY) -m src.traffic

fake_detection: fact_image
	set -a && . ./.env && set +a && $(PY) -m src.fake_detection

gold: fake_detection  ## gold marts from silver (fake detections unless the real ones are passed in Dagster)
	set -a && . ./.env && set +a && $(PY) -m src.gold

publish: fact_image  ## validate against contracts/ and upload silver + gold + contract docs to the R2 lake bucket
	set -a && . ./.env && set +a && $(PY) -m src.lake_r2 silver gold

clean-silver:   ## bronze (data/raw) is never touched
	rm -rf data/silver data/gold

api:            ## image + gold API (api_spec.md) on http://127.0.0.1:8080, local only
	set -a && . ./.env && set +a && .venv/bin/uvicorn api.app:app --host 127.0.0.1 --port 8080

frontend-venv:  ## dashboard has its own deps (frontend/requirements.txt), kept apart from the pipeline venv
	python3.12 -m venv .venv-frontend && .venv-frontend/bin/pip install -r frontend/requirements.txt

frontend:       ## Streamlit dashboard on http://127.0.0.1:8501, reads the API (run `make api` first)
	cd frontend && GOLD_SOURCE=api IMAGE_SOURCE=api API_BASE_URL=http://127.0.0.1:8080 DATA_DIR=$(CURDIR)/data \
	../.venv-frontend/bin/streamlit run app.py --server.address 127.0.0.1 --server.port 8501

boxes:          ## boxes on R2 landing -> silver fact_detection_box for the API; needs the counts detection_ingest accepted (make detection does both)
	set -a && . ./.env && set +a && $(PY) -m src.detection_box
