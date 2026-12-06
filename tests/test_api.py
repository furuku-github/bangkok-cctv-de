"""Image API (api/app.py, src/serving.py) and the box ingest (src/detection_box.py) on a tiny fake lake."""
from __future__ import annotations

import dagster as dg
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src import config
from src.detection_box import BoxesRejected, build_fact_detection_box
from src.io import write_parquet
from src.serving import to_api_id, to_silver_id

TZ = config.TZ


def _fact_image() -> pd.DataFrame:
    t = [pd.Timestamp(f"2026-08-25 17:{m:02d}:05", tz=TZ) for m in (0, 10, 20, 30)]
    return pd.DataFrame({
        "image_id": [f"7_{ts.strftime('%Y%m%d%H%M%S')}" for ts in t],
        "camera_id": pd.array([7] * 4, dtype="Int64"), "captured_at": t,
        "capture_hour": [ts.floor("h") for ts in t],
        "is_valid": [True, True, False, False], "reject_reason": pd.array([None, None, "blank", "duplicate"],
                                                                          dtype="string"),
        "width": pd.array([352] * 4, dtype="Int64"), "height": pd.array([288] * 4, dtype="Int64"),
        "file_name": [f"7_a_b_{ts.strftime('%Y%m%d_%H%M%S')}.jpg" for ts in t],
        "path": [f"7/7_a_b_{ts.strftime('%Y%m%d_%H%M%S')}.jpg" for ts in t]})


def _boxes() -> tuple[pd.DataFrame, pd.DataFrame]:
    boxes = pd.DataFrame({"image_id": ["7_20260825170005"] * 2, "model_version": ["m@1"] * 2, "box_idx": [0, 1],
                          "class": ["car", "truck"], "score": [0.6, 0.9],
                          "x1": [1.0, 10.0], "y1": [1.0, 10.0], "x2": [5.0, 20.0], "y2": [5.0, 20.0]})
    counts = pd.DataFrame({"image_id": ["7_20260825170005", "7_20260825171005"], "model_version": ["m@1"] * 2,
                           "n_car": [1, 0], "n_motorcycle": [0, 0], "n_bus": [0, 0], "n_truck": [1, 0]})
    return boxes, counts


def test_ids_both_formats():
    assert to_silver_id("1028_20260825_061012") == "1028_20260825061012"
    assert to_silver_id("1028_20260825061012") == "1028_20260825061012"
    assert to_silver_id("1028_2026_x") is None
    assert to_api_id("1028_20260825061012") == "1028_20260825_061012"


def test_box_ingest_keeps_empty_images():
    boxes, counts = _boxes()
    out = build_fact_detection_box(boxes, counts, _fact_image())
    assert len(out) == 3 and out.box_idx.isna().sum() == 1          # image with no vehicle kept as one null row
    assert set(out.image_id) == {"7_20260825170005", "7_20260825171005"}


@pytest.mark.parametrize("change", ["count", "class", "box", "unknown"])
def test_box_ingest_rejects(change):
    boxes, counts = _boxes()
    if change == "count":
        counts.loc[0, "n_car"] = 2
    elif change == "class":
        boxes.loc[0, "class"] = "bicycle"
    elif change == "box":
        boxes.loc[0, "x2"] = 0.5
    else:
        boxes.loc[0, "image_id"] = counts.loc[0, "image_id"] = "9_20260825170005"
    with pytest.raises(BoxesRejected):
        build_fact_detection_box(boxes, counts, _fact_image())


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("API_DATA_SOURCE", "local")
    for k in ("R2_ENDPOINT", "R2_PUBLIC_BASE_URL", "API_KEY", "DETECTION_MODEL_VERSION"):
        monkeypatch.delenv(k, raising=False)
    img = _fact_image()
    write_parquet(img, config.silver_path("fact_image"))
    write_parquet(build_fact_detection_box(*_boxes(), img), config.silver_path("fact_detection_box"))
    write_parquet(pd.DataFrame({"camera_id": [7]}), config.gold_path("dim_camera"))
    from api import app as app_mod
    monkeypatch.setattr(app_mod, "store", app_mod.serving.Store(check_every_s=0))
    return TestClient(app_mod.app)


def test_list_images(client):
    r = client.get("/api/v1/cameras/7/images", params={"date": "2026-08-25", "hour": 17})
    assert r.status_code == 200
    got = [(i["image_id"], i["status"]) for i in r.json()["images"]]
    assert got == [("7_20260825_170005", "valid"), ("7_20260825_171005", "valid"),
                   ("7_20260825_172005", "blank"), ("7_20260825_173005", "frozen")]
    assert client.get("/api/v1/cameras/7/images", params={"date": "2026-08-25", "hour": 3}).json()["images"] == []


def test_not_processed_when_no_boxes(client, tmp_path):
    config.silver_path("fact_detection_box").unlink()
    r = client.get("/api/v1/cameras/7/images", params={"date": "2026-08-25", "hour": 17})
    assert [i["status"] for i in r.json()["images"]][:2] == ["not_processed", "not_processed"]


def test_image_detail(client):
    r = client.get("/api/v1/images/7_20260825_170005")
    assert r.status_code == 200 and r.headers["etag"] and "max-age=3600" in r.headers["cache-control"]
    j = r.json()
    assert [d["class"] for d in j["detections"]] == ["truck", "car"]     # sorted by confidence
    assert j["counts"] == {"car": 1, "motorcycle": 0, "bus": 0, "truck": 1}
    assert j["image"]["width"] == 352 and j["model"]["version"] == "m@1"
    assert j["image"]["url"].endswith("/api/v1/images/7_20260825_170005/jpeg")   # no R2 -> served locally
    assert client.get("/api/v1/images/7_20260825_170005", headers={"If-None-Match": r.headers["etag"]}
                      ).status_code == 304
    blank = client.get("/api/v1/images/7_20260825172005").json()
    assert blank["status"] == "blank" and blank["detections"] == [] and blank["model"] is None


def test_errors_use_envelope(client):
    assert client.get("/api/v1/images/7_20260825_999999").json()["error"]["code"] == "image_not_found"
    assert client.get("/api/v1/cameras/8/images", params={"date": "2026-08-25", "hour": 1}
                      ).json()["error"]["code"] == "camera_not_found"
    r = client.get("/api/v1/cameras/7/images", params={"date": "2026-08-25", "hour": 24})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_params"
    assert client.get("/api/v1/gold/files/secret.txt").status_code == 404


def test_gold_manifest_and_file(client):
    m = client.get("/api/v1/gold/manifest")
    assert m.headers["cache-control"] == "no-cache"
    t = m.json()["tables"][0]
    assert t["name"] == "dim_camera" and t["rows"] == 1 and len(t["sha256"]) == 64
    assert client.get(t["url"]).content[:4] == b"PAR1"


def test_api_key(client, monkeypatch):
    monkeypatch.setenv("API_KEY", "k")
    assert client.get("/api/v1/gold/manifest").status_code == 401
    assert client.get("/api/v1/gold/manifest", headers={"X-API-Key": "k"}).status_code == 200


# ---- what frontend/dashboard reads (data.py, images.py, viewer.py, views/camera.py); change both sides together
def test_frontend_contract(client):
    m = client.get("/api/v1/gold/manifest").json()
    assert {"version", "tables"} <= m.keys() and {"name", "url"} <= m["tables"][0].keys()
    frames = client.get("/api/v1/cameras/7/images", params={"date": "2026-08-25", "hour": 17}).json()["images"]
    assert {"image_id", "captured_at", "status"} <= frames[0].keys()
    j = client.get(f"/api/v1/images/{frames[0]['image_id']}").json()
    assert {"status", "image", "detections", "counts", "model"} <= j.keys()
    assert {"url", "width", "height"} <= j["image"].keys()
    d = j["detections"][0]
    assert {"class", "confidence", "bbox"} <= d.keys() and {"x1", "y1", "x2", "y2"} <= d["bbox"].keys()
    assert "class_agnostic_nms" in j["model"]


def test_public_base_url_for_the_browser(client, monkeypatch):
    # in Docker the dashboard calls http://api:8080, but URLs in the answers are opened by the browser
    monkeypatch.setenv("API_PUBLIC_BASE_URL", "http://127.0.0.1:8080")
    t = client.get("/api/v1/gold/manifest").json()["tables"][0]
    assert t["url"].startswith("http://127.0.0.1:8080/api/v1/gold/files/")
    url = client.get("/api/v1/images/7_20260825_170005").json()["image"]["url"]
    assert url == "http://127.0.0.1:8080/api/v1/images/7_20260825_170005/jpeg"


# ---- box ingest follows the detection gate; publish waits for both ingests; reload never drops good data
def test_box_ingest_keeps_only_the_accepted_model():
    boxes, counts = _boxes()
    other = boxes.assign(model_version="old@0")
    out = build_fact_detection_box(pd.concat([boxes, other]), counts, _fact_image())
    assert set(out.model_version) == {"m@1"}
    with pytest.raises(BoxesRejected, match="accepted counts"):
        build_fact_detection_box(other, counts, _fact_image())


def test_box_run_needs_accepted_counts(tmp_path, monkeypatch):
    from src import detection, detection_box
    from src.detection import NotDelivered
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REQUIRE_REAL_DETECTION", "")
    img = _fact_image()
    write_parquet(img, config.silver_path("fact_image"))
    boxes, counts = _boxes()

    def fetch(d):
        boxes.to_parquet(d / "b.parquet")
        return d / "b.parquet"

    monkeypatch.setattr(detection_box, "fetch", fetch)
    monkeypatch.setattr(detection, "read_silver", lambda: None)
    assert detection_box.run() is None                                  # gate has accepted nothing yet
    monkeypatch.setattr(detection, "read_silver", lambda: counts)
    assert detection_box.run()["boxes"] == 2
    monkeypatch.setattr(detection_box, "fetch", lambda d: None)         # box file gone after boxes were served
    with pytest.raises(NotDelivered):
        detection_box.run()
    monkeypatch.setattr(detection, "read_silver", lambda: None)
    with pytest.raises(NotDelivered):
        detection_box.run()


def test_publish_waits_for_ingests():
    from defs.definitions import defs
    g = defs.get_repository_def().asset_graph
    up = lambda k: {a.to_user_string() for a in g.get(dg.AssetKey(k)).parent_keys}   # noqa: E731
    assert {"detection_ingest", "detection_box_ingest"} <= up("r2_lake_silver")
    assert "detection_ingest" in up("detection_box_ingest")


def test_store_keeps_old_data_when_reload_fails(client, monkeypatch):
    from api import app as app_mod
    store = app_mod.store
    first = store.get()
    write_parquet(pd.DataFrame({"x": [1]}), config.silver_path("fact_detection_box"))   # broken file
    again = store.get()
    assert again is first                                               # old snapshot still served
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/v1/images/7_20260825_170005").json()["detections"]


def test_store_first_load_failure_raises(tmp_path, monkeypatch):
    from src import serving
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("API_DATA_SOURCE", "local")                     # R2 keys in the env must not matter
    with pytest.raises(Exception):
        serving.Store(check_every_s=0).get()                            # no fact_image: nothing to serve


def test_r2_mirror_serves_what_is_published(tmp_path, monkeypatch):
    import hashlib
    import io
    import json
    from src import r2, serving
    img = _fact_image()
    buf = {}
    for key, df in {"silver/fact_image.parquet": img,
                    "silver/fact_detection_box.parquet": build_fact_detection_box(*_boxes(), img),
                    "gold/dim_camera.parquet": pd.DataFrame({"camera_id": [7, 8]})}.items():
        b = io.BytesIO()
        df.to_parquet(b)
        buf[key] = b.getvalue()
    md5 = {k: hashlib.md5(v).hexdigest() for k, v in buf.items()}
    manifest = {"layers": {
        "silver": {"files": {k: {"md5": v} for k, v in md5.items() if k.startswith("silver/")}},
        "gold": {"files": {"gold/dim_camera.parquet": {"md5": md5["gold/dim_camera.parquet"]}},
                 "published_at": "2026-12-04T18:00:00+00:00"}}}
    store = {**buf, "_manifest.json": json.dumps(manifest).encode()}
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "local"))      # empty: must not be read
    monkeypatch.setenv("API_DATA_SOURCE", "r2")
    monkeypatch.setenv("API_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(r2, "get_bytes", lambda key, **_: store.get(key))
    monkeypatch.setattr(serving, "mirror", serving.R2Mirror(check_every_s=0))
    snap = serving.Store(check_every_s=0).get()
    assert len(snap.images) == 4 and snap.model_version == "m@1"
    m = serving.gold_manifest("http://h")
    assert m["version"] == "2026-12-05T01:00:00+07:00" and m["tables"][0]["rows"] == 2

    store["gold/dim_camera.parquet"] = b"half-way"                # publish in progress: md5 mismatch
    serving.mirror.refresh(force=True)                            # logged, cached copy kept
    assert serving.gold_manifest("http://h")["tables"][0]["rows"] == 2
