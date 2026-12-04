"""Photo channel (channel 2 in api_spec.md): image lists and one-image detections.

IMAGE_SOURCE=api   -> GET /api/v1/cameras/{id}/images?date=&hour=  and  GET /api/v1/images/{image_id}
IMAGE_SOURCE=local -> placeholder: lists files in IMAGES_DIR and returns the photo with no boxes
                      (status "not_processed"), except a few sample images in fixtures/.
Both return the same payload shape, so the UI code does not care which one is active.
"""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

from . import config

ID_RE = re.compile(r"^(\d+)_.*_(\d{8})_(\d{6})\.(?:jpe?g|png|webp)$", re.IGNORECASE)
CLASSES = ("car", "motorcycle", "bus", "truck")


def _headers() -> dict:
    return {"X-API-Key": config.API_KEY} if config.API_KEY else {}


@lru_cache(maxsize=1)
def _fixture() -> dict:
    p = config.FIXTURES_DIR / "sample_detections.json"
    if not p.exists():
        return {"images": {}, "model": None}
    return json.loads(p.read_text(encoding="utf-8"))


def sample_image_ids() -> list[str]:
    return list(_fixture().get("images", {}).keys())


# ------------------------------------------------------------------ listing
@st.cache_data(show_spinner=False)
def _local_files(camera_id: int, images_dir: str) -> pd.DataFrame:
    folder = Path(images_dir) / str(camera_id)
    rows = []
    if folder.is_dir():
        with os.scandir(folder) as it:
            for e in it:
                m = ID_RE.match(e.name)
                if m and e.is_file():
                    cid, ymd, hms = m.groups()
                    rows.append({
                        "image_id": f"{cid}_{ymd}_{hms}",
                        "captured_at": datetime.strptime(ymd + hms, "%Y%m%d%H%M%S"),
                        "path": e.path,
                    })
    df = pd.DataFrame(rows, columns=["image_id", "captured_at", "path"])
    return df.sort_values("captured_at").reset_index(drop=True)


@st.cache_data(show_spinner=False, ttl=600)
def _api_list(base: str, camera_id: int, d: str, hour: int) -> dict:
    r = requests.get(f"{base}/api/v1/cameras/{camera_id}/images", params={"date": d, "hour": hour},
                     headers=_headers(), timeout=config.API_TIMEOUT_S)
    r.raise_for_status()
    return r.json()


def list_images(camera_id: int, d: date, hour: int) -> tuple[list[dict], str | None]:
    """Images of one camera in one hour, oldest first: [{image_id, captured_at, status}]."""
    if config.IMAGE_SOURCE == "api":
        if not config.API_BASE_URL:
            return [], "IMAGE_SOURCE=api but API_BASE_URL is not set"
        try:
            data = _api_list(config.API_BASE_URL, int(camera_id), d.isoformat(), int(hour))
            return data.get("images", []), None
        except Exception as e:  # noqa: BLE001
            return [], f"{type(e).__name__}: {e}"

    files = _local_files(int(camera_id), str(config.IMAGES_DIR))
    if files.empty:
        return [], None
    sel = files[(files["captured_at"].dt.date == d) & (files["captured_at"].dt.hour == hour)]
    samples = set(sample_image_ids())
    return [{"image_id": r.image_id,
             "captured_at": r.captured_at.isoformat() + "+07:00",
             "status": "valid" if r.image_id in samples else "not_processed"}
            for r in sel.itertuples()], None


def local_hours_with_samples() -> list[tuple[int, date, int]]:
    """(camera_id, date, hour) of the sample images, to jump straight to a frame with boxes."""
    out = []
    for iid in sample_image_ids():
        cid, ymd, hms = iid.split("_")
        out.append((int(cid), datetime.strptime(ymd, "%Y%m%d").date(), int(hms[:2])))
    return out


# ------------------------------------------------------------------ one image
@st.cache_data(show_spinner=False, ttl=3600, max_entries=512)
def _api_image(base: str, image_id: str) -> dict:
    r = requests.get(f"{base}/api/v1/images/{image_id}", headers=_headers(), timeout=config.API_TIMEOUT_S)
    r.raise_for_status()
    return r.json()


@st.cache_data(show_spinner=False, max_entries=256)
def _local_image(camera_id: int, image_id: str, images_dir: str) -> dict:
    files = _local_files(camera_id, images_dir)
    hit = files[files["image_id"] == image_id]
    if hit.empty:
        return {"image_id": image_id, "camera_id": camera_id, "status": "missing",
                "_error": "file not found", "_source": "local", "detections": []}
    path = hit.iloc[0]["path"]
    raw = Path(path).read_bytes()
    from PIL import Image  # local import: only needed for the placeholder
    with Image.open(path) as im:
        w, h = im.size
    payload = {
        "image_id": image_id,
        "camera_id": camera_id,
        "captured_at": hit.iloc[0]["captured_at"].isoformat() + "+07:00",
        "status": "not_processed",
        "image": {"url": "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii"),
                  "expires_at": None, "width": w, "height": h, "content_type": "image/jpeg"},
        "model": None,
        "detections": [],
        "counts": None,
        "_source": "local",
    }
    sample = _fixture().get("images", {}).get(image_id)
    if sample:
        dets = [{"class": b[0], "confidence": None,
                 "bbox": {"x1": b[1], "y1": b[2], "x2": b[3], "y2": b[4]}} for b in sample["boxes"]]
        payload.update({
            "status": "valid",
            "model": _fixture().get("model"),
            "detections": dets,
            "counts": {c: sum(d["class"] == c for d in dets) for c in CLASSES},
            "_source": "sample",
        })
    return payload


def get_image(camera_id: int, image_id: str) -> dict:
    """One image in the API response shape (see api_spec.md section 3.2)."""
    if config.IMAGE_SOURCE == "api":
        if not config.API_BASE_URL:
            return {"image_id": image_id, "status": "error", "detections": [],
                    "_error": "IMAGE_SOURCE=api but API_BASE_URL is not set", "_source": "api"}
        try:
            data = dict(_api_image(config.API_BASE_URL, image_id))
            data["_source"] = "api"
            return data
        except Exception as e:  # noqa: BLE001
            return {"image_id": image_id, "status": "error", "detections": [],
                    "_error": f"{type(e).__name__}: {e}", "_source": "api"}
    return _local_image(int(camera_id), image_id, str(config.IMAGES_DIR))
