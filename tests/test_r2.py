"""R2 upload logic against an in-memory S3 stub (no network)."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src import lake_r2, r2


class _Missing(Exception):
    def __init__(self):
        super().__init__("not found")
        self.response = {"Error": {"Code": "404"}}


class FakeS3:
    """Enough of the boto3 S3 client for src/r2.py; records the order of puts."""

    def __init__(self):
        self.objects: dict[tuple[str, str], dict] = {}
        self.puts: list[tuple[str, str]] = []
        self.copies: list[tuple[str, str]] = []
        self._clock = datetime(2026, 12, 4, tzinfo=timezone.utc)

    def put_object(self, Bucket, Key, Body, ContentType=None, ContentMD5=None):
        md5 = hashlib.md5(Body)
        assert ContentMD5 == base64.b64encode(md5.digest()).decode()
        self._clock += timedelta(seconds=1)
        self.objects[(Bucket, Key)] = {"body": Body, "etag": md5.hexdigest(), "ctype": ContentType,
                                       "last_modified": self._clock}
        self.puts.append((Bucket, Key))
        return {"ETag": f'"{md5.hexdigest()}"'}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise _Missing()
        return {"ETag": f'"{self.objects[(Bucket, Key)]["etag"]}"'}

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise _Missing()
        from io import BytesIO
        return {"Body": BytesIO(self.objects[(Bucket, Key)]["body"])}

    def copy_object(self, Bucket, Key, CopySource):
        src = self.objects[(CopySource["Bucket"], CopySource["Key"])]
        self._clock += timedelta(seconds=1)
        self.objects[(Bucket, Key)] = {**src, "last_modified": self._clock}
        self.copies.append((CopySource["Key"], Key))
        return {"CopyObjectResult": {"ETag": f'"{src["etag"]}"'}}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        fake = self

        class P:
            def paginate(self, Bucket, Prefix=""):
                yield {"Contents": [{"Key": k, "Size": len(o["body"]), "ETag": f'"{o["etag"]}"',
                                     "LastModified": o["last_modified"]}
                                    for (b, k), o in sorted(fake.objects.items()) if b == Bucket and k.startswith(Prefix)]}
        return P()


R2_ENV = {"R2_ENDPOINT": "https://x.r2.cloudflarestorage.com", "R2_ACCESS_KEY_ID": "id",
          "R2_SECRET_ACCESS_KEY": "secret", "R2_LAKE_BUCKET": "lake", "R2_LANDING_BUCKET": "landing"}


@pytest.fixture
def s3(monkeypatch, tmp_path):
    for k, v in R2_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("IMAGES_DIR", raising=False)
    fake = FakeS3()
    monkeypatch.setattr(r2, "client", lambda: fake)
    return fake


def _write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------- settings
def test_not_configured_skips_without_error(monkeypatch):
    for k in R2_ENV:
        monkeypatch.delenv(k, raising=False)
    assert not r2.enabled()
    for layer, fn in lake_r2.PUBLISH.items():
        out = fn()
        assert "skipped" in out and "R2_ENDPOINT" in out["skipped"], layer


def test_skip_reason_never_contains_secret(monkeypatch):
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "supersecret")
    monkeypatch.delenv("R2_ENDPOINT", raising=False)
    assert "supersecret" not in r2.skip_reason()


# ---------------------------------------------------------------- r2 primitives
def test_put_writes_only_lake_and_etag_is_md5(s3, tmp_path):
    f = _write(tmp_path / "a.parquet", b"hello")
    md5 = r2.put_file(f, "silver/a.parquet")
    assert md5 == hashlib.md5(b"hello").hexdigest()
    assert s3.puts == [("lake", "silver/a.parquet")]
    assert s3.objects[("lake", "silver/a.parquet")]["ctype"] == "application/vnd.apache.parquet"


def test_delete_only_smoke_prefix(s3):
    with pytest.raises(r2.R2Error):
        r2.delete_smoke("silver/a.parquet")
    r2.put_bytes(b"x", "_smoke/t.txt")
    r2.delete_smoke("_smoke/t.txt")
    assert not r2.exists("_smoke/t.txt")


def test_get_missing_returns_none(s3, tmp_path):
    assert r2.get_bytes("nope") is None
    assert r2.get_file("nope", tmp_path / "x", bucket="landing") is None


def test_sync_skips_same_md5_and_refuses_to_overwrite_write_once(s3, tmp_path):
    a, b = _write(tmp_path / "a.json", b"1"), _write(tmp_path / "b.json", b"2")
    pairs = [(a, "bronze/x/a.json"), (b, "bronze/x/b.json")]
    assert len(r2.sync(pairs, immutable=True).uploaded) == 2
    rep = r2.sync(pairs, immutable=True)
    assert rep.uploaded == [] and rep.skipped == 2
    _write(a, b"changed")
    with pytest.raises(r2.R2Error, match="write-once"):
        r2.sync(pairs, immutable=True)
    assert r2.sync(pairs, immutable=False).uploaded == ["bronze/x/a.json"]   # silver/gold may be replaced
    assert r2.remote_status(pairs) == {"bronze/x/a.json": "ok", "bronze/x/b.json": "ok"}


# ---------------------------------------------------------------- lake layout
def test_bronze_pairs_exclude_images_zip_tmp(s3, tmp_path):
    raw = tmp_path / "data" / "raw"
    _write(raw / "images" / "1" / "1_a_b_20260825_060000.jpg")
    _write(raw / "course" / "fetched=2026-11-17" / "cctv_images.zip")
    _write(raw / "course" / "fetched=2026-11-17" / "cctv_info.csv")
    _write(raw / "longdo" / "fetched=2026-12-01" / "page_001.json")
    _write(raw / "longdo" / "fetched=2026-12-01" / "page_002.json.tmp")
    _write(raw / "longdo" / ".DS_Store")
    keys = [k for _, k in lake_r2.bronze_pairs(raw)]
    assert keys == ["bronze/course/fetched=2026-11-17/cctv_info.csv", "bronze/longdo/fetched=2026-12-01/page_001.json"]


def test_images_raw_to_bronze_valid_copied_to_silver(s3, tmp_path, monkeypatch):
    images = tmp_path / "data" / "raw" / "images"
    good, dup = "26_แยก_ขาเข้า_20260826_140042.jpg", "26_แยก_ขาเข้า_20260826_141042.jpg"
    _write(images / "26" / good, b"good")
    _write(images / "26" / dup, b"dup")
    _write(images / "26" / "broken name.jpg", b"?")
    _write(images / "26" / ".DS_Store")
    fi = pd.DataFrame({"image_id": ["26_20260826140042", "26_20260826141042", None],
                       "path": [f"26/{good}", f"26/{dup}", "26/broken name.jpg"],
                       "is_valid": [True, False, False]})
    silver = tmp_path / "data" / "silver"
    silver.mkdir(parents=True)
    fi.to_parquet(silver / "fact_image.parquet")

    out = lake_r2.publish_bronze_images()
    assert out["files"] == 3 and s3.puts[-1] == ("lake", "_manifest.json")
    assert ("lake", f"bronze/images/26/{good}") in s3.puts and ("lake", "bronze/images/26/broken name.jpg") in s3.puts

    s3.puts.clear()
    out = lake_r2.publish_silver_images()
    assert out["files"] == 1 and out["copied_in_r2"] == 1 and out["mb_uploaded"] == 0
    assert s3.copies == [(f"bronze/images/26/{good}", "silver/images/26/26_20260826140042.jpg")]
    assert s3.puts == [("lake", "_manifest.json")]           # nothing uploaded twice
    assert lake_r2.publish_silver_images()["skipped_same_md5"] == 1

    fi.loc[0, "path"] = "26/missing.jpg"
    with pytest.raises(FileNotFoundError):
        lake_r2.silver_image_pairs(fi, images)


def test_silver_images_uploaded_when_bronze_copy_missing(s3, tmp_path):
    images = tmp_path / "data" / "raw" / "images"
    _write(images / "7" / "7_a_b_20260825_060000.jpg", b"img")
    fi = pd.DataFrame({"image_id": ["7_20260825060000"], "path": ["7/7_a_b_20260825_060000.jpg"], "is_valid": [True]})
    (tmp_path / "data" / "silver").mkdir(parents=True)
    fi.to_parquet(tmp_path / "data" / "silver" / "fact_image.parquet")
    out = lake_r2.publish_silver_images()
    assert out["copied_in_r2"] == 0 and ("lake", "silver/images/7/7_20260825060000.jpg") in s3.puts


def _silver_gold(tmp_path, monkeypatch):
    """Minimal silver + gold folders; contract validation is stubbed (tested elsewhere)."""
    monkeypatch.setattr(lake_r2, "validate", lambda name, df: df)
    data = tmp_path / "data"
    for layer, names in (("silver", ["dim_camera", "fact_image", "weather_hourly"]),
                         ("gold", ["dim_camera", "mart_camera_hourly", "mart_district_daily", "mart_incident",
                                   "mart_traffic_validation"])):
        for n in names:
            (data / layer).mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"a": [1, 2]}).to_parquet(data / layer / f"{n}.parquet")
    pd.DataFrame({"image_id": ["1_20260825060000"], "model_version": ["m-1"]}).to_parquet(
        data / "silver" / "fact_detection.parquet")


def test_publish_uploads_manifest_last(s3, tmp_path, monkeypatch):
    _silver_gold(tmp_path, monkeypatch)
    monkeypatch.delenv("GOLD_MODEL_VERSION", raising=False)
    out = lake_r2.publish_silver()
    assert out["uploaded"] == out["files"] and s3.puts[-1] == ("lake", "_manifest.json")
    assert ("lake", "silver/weather_hourly.parquet") in s3.puts      # every silver table, not only contract ones
    assert ("lake", "contracts/schemas.py") in s3.puts

    s3.puts.clear()
    out = lake_r2.publish_gold()
    assert s3.puts[-1] == ("lake", "_manifest.json") and len(s3.puts) == 6
    manifest = json.loads(r2.get_bytes("_manifest.json"))
    assert manifest["detection_model_version"] == "m-1"
    assert set(manifest["layers"]) == {"silver", "gold"}             # layers are merged, not replaced
    assert manifest["layers"]["gold"]["files"]["gold/mart_incident.parquet"]["rows"] == 2


def test_publish_refuses_icloud_placeholders(s3, tmp_path, monkeypatch):
    _silver_gold(tmp_path, monkeypatch)
    monkeypatch.setattr(lake_r2, "not_downloaded", lambda paths: list(paths)[:1])
    with pytest.raises(lake_r2.NotDownloaded):
        lake_r2.publish_gold()
    assert s3.puts == []


def test_images_read_from_course_zip_when_present(s3, tmp_path):
    import unicodedata
    import zipfile
    name = "26_แยก_ขาเข้า_20260826_140042.jpg"
    zdir = tmp_path / "data" / "raw" / "course" / "fetched=2026-11-17"
    zdir.mkdir(parents=True)
    with zipfile.ZipFile(zdir / "cctv_images.zip", "w") as zf:
        zf.writestr("cctv_images/26/" + unicodedata.normalize("NFD", name), b"raw-bytes")
        zf.writestr("__MACOSX/cctv_images/26/._x.jpg", b"junk")
    fi = pd.DataFrame({"image_id": ["26_20260826140042"], "path": [f"26/{name}"], "is_valid": [True]})
    (tmp_path / "data" / "silver").mkdir(parents=True)
    fi.to_parquet(tmp_path / "data" / "silver" / "fact_image.parquet")

    assert lake_r2.publish_bronze_images()["files"] == 1          # no extracted folder needed
    assert s3.objects[("lake", f"bronze/images/26/{name}")]["body"] == b"raw-bytes"   # NFC key
    out = lake_r2.publish_silver_images()
    assert out["copied_in_r2"] == 1 and out["mb_uploaded"] == 0
