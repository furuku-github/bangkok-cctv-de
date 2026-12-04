"""Runtime settings, all overridable with environment variables (see api_spec.md at the repo root)."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # frontend/
REPO_DIR = BASE_DIR.parent

# Same variables as the DE pipeline (src/config.py): DATA_DIR is the lake root, gold lives in $DATA_DIR/gold.
DATA_DIR = Path(os.getenv("DATA_DIR", REPO_DIR / "data"))
GOLD_DIR = Path(os.getenv("GOLD_DIR", DATA_DIR / "gold"))
IMAGES_DIR = Path(os.getenv("IMAGES_DIR", DATA_DIR / "raw" / "images"))
FIXTURES_DIR = BASE_DIR / "fixtures"

# Where the gold parquet comes from: "api" (GET {API_BASE_URL}/api/v1/gold/manifest) or "local" (GOLD_DIR).
GOLD_SOURCE = os.getenv("GOLD_SOURCE", "api").strip().lower()
# Where photos + detections come from: "api" or "local" (IMAGES_DIR, no boxes except fixtures/).
IMAGE_SOURCE = os.getenv("IMAGE_SOURCE", "api").strip().lower()

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8080").strip().rstrip("/")
API_KEY = os.getenv("API_KEY", "").strip()
API_TIMEOUT_S = float(os.getenv("API_TIMEOUT_S", "10"))

# How often to re-check the gold version (seconds).
GOLD_TTL_S = int(os.getenv("GOLD_TTL_S", "600"))

GOLD_TABLES = ("dim_camera", "mart_camera_hourly", "mart_traffic_validation")
