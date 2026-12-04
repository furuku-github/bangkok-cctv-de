# One image for all three services (code server, webserver, daemon).
# Runs launched from the UI execute inside the `code` container (DefaultRunLauncher -> gRPC).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DAGSTER_HOME=/opt/dagster/dagster_home \
    PYTHONPATH=/opt/dagster/app

WORKDIR /opt/dagster/app

# Pinned to the versions the pipeline was tested with (pip freeze of the dev venv).
COPY requirements.txt requirements.lock ./
RUN pip install -r requirements.txt -c requirements.lock

COPY src/ src/
COPY api/ api/
COPY scrapers/ scrapers/
COPY defs/ defs/
COPY contracts/ contracts/
COPY tests/ tests/
COPY scripts/ scripts/
COPY docker/dagster.yaml ${DAGSTER_HOME}/dagster.yaml
COPY docker/workspace.yaml ./workspace.yaml

# data/ is bind-mounted at runtime (see docker-compose.yml), never baked in.
