"""Cloudflare R2 through its S3 API (boto3). Shared layer + lake backup; the model repo's landing bucket.

    R2_ENDPOINT=https://<account_id>.r2.cloudflarestorage.com
    R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY      token de-pipeline: read+write lake, read landing
    R2_LAKE_BUCKET                               written here only
    R2_LANDING_BUCKET                            the model repo writes it; this code only reads it

Every write goes to the lake bucket: no function here takes a bucket to write to, so the landing bucket cannot be
written by mistake. Uploads are single-part put_object with Content-MD5, so R2 rejects a corrupted body and the
returned ETag is the md5 of the file (multipart ETags are not), which is what the checks compare.
Key and secret are never logged or put into an error message.
"""
from __future__ import annotations

import base64
import hashlib
import mimetypes
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

REQUIRED_ENV = ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_LAKE_BUCKET")
SMOKE_PREFIX = "_smoke/"
CONTENT_TYPES = {".parquet": "application/vnd.apache.parquet", ".geojson": "application/geo+json",
                 ".md": "text/markdown; charset=utf-8", ".py": "text/x-python; charset=utf-8",
                 ".csv": "text/csv; charset=utf-8", ".json": "application/json", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".txt": "text/plain; charset=utf-8"}


class R2Error(RuntimeError):
    """An upload or listing did not end as expected (message never contains credentials)."""


# ---------------------------------------------------------------- settings
def missing_env() -> list[str]:
    return [k for k in REQUIRED_ENV if not (os.environ.get(k) or "").strip()]


def enabled() -> bool:
    """All of REQUIRED_ENV set. Unset = every R2 step is skipped (anyone can run the pipeline without R2)."""
    return not missing_env()


def skip_reason() -> str:
    return f"R2 not configured (missing {', '.join(missing_env())}); skipped"


def lake_bucket() -> str:
    return os.environ["R2_LAKE_BUCKET"].strip()


def landing_bucket() -> str | None:
    return (os.environ.get("R2_LANDING_BUCKET") or "").strip() or None


@lru_cache(maxsize=4)
def _client(endpoint: str, key_id: str, secret: str):
    import boto3
    from botocore.config import Config

    return boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=key_id, aws_secret_access_key=secret,
                        region_name="auto",
                        config=Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"},
                                      max_pool_connections=32))


def client():
    """boto3 S3 client for R2 (thread-safe, cached per credentials)."""
    if not enabled():
        raise R2Error(skip_reason())
    env = os.environ
    return _client(env["R2_ENDPOINT"].strip(), env["R2_ACCESS_KEY_ID"].strip(), env["R2_SECRET_ACCESS_KEY"].strip())


# ---------------------------------------------------------------- helpers
# A source is a local Path or any object with read_bytes() and .size (e.g. a member of the course zip).
def md5_of(src) -> str:
    if not isinstance(src, Path):
        return hashlib.md5(src.read_bytes()).hexdigest()  # noqa: S324 - small files
    h = hashlib.md5()  # noqa: S324 - integrity check that matches the S3 ETag, not security
    with src.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def size_of(src) -> int:
    return src.stat().st_size if isinstance(src, Path) else int(src.size)


def content_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return CONTENT_TYPES.get(suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def _etag(value: str | None) -> str:
    return (value or "").strip('"')


def _code(err: Exception) -> str:
    return str(getattr(err, "response", {}).get("Error", {}).get("Code", ""))


# ---------------------------------------------------------------- operations
def put_bytes(data: bytes, key: str, ctype: str | None = None, s3=None) -> str:
    """Upload to the lake bucket in one part; R2 verifies Content-MD5. Returns the md5 (= ETag)."""
    s3 = s3 or client()
    digest = hashlib.md5(data)  # noqa: S324
    resp = s3.put_object(Bucket=lake_bucket(), Key=key, Body=data, ContentType=ctype or content_type(key),
                         ContentMD5=base64.b64encode(digest.digest()).decode())
    md5 = digest.hexdigest()
    if _etag(resp.get("ETag")) != md5:
        raise R2Error(f"{key}: ETag after upload does not match the local md5")
    return md5


def put_file(src, key: str, s3=None) -> str:
    """Upload one source (local Path or zip member) to the lake bucket. Returns its md5 (checked against the ETag)."""
    return put_bytes(src.read_bytes(), key, content_type(key), s3)


def head(key: str, bucket: str | None = None, s3=None) -> dict | None:
    """Object metadata, or None when the key does not exist. bucket=None -> lake."""
    s3 = s3 or client()
    try:
        return s3.head_object(Bucket=bucket or lake_bucket(), Key=key)
    except Exception as e:  # botocore ClientError; 404 = absent
        if _code(e) in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def exists(key: str, bucket: str | None = None, s3=None) -> bool:
    return head(key, bucket, s3) is not None


def get_bytes(key: str, bucket: str | None = None, s3=None) -> bytes | None:
    """Object content, or None when absent. bucket=None -> lake (landing can be read, never written)."""
    s3 = s3 or client()
    try:
        return s3.get_object(Bucket=bucket or lake_bucket(), Key=key)["Body"].read()
    except Exception as e:
        if _code(e) in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def get_file(key: str, dest: Path, bucket: str | None = None, s3=None) -> Path | None:
    """Download to dest atomically (tmp + rename). None when the key does not exist."""
    data = get_bytes(key, bucket, s3)
    if data is None:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def list_keys(prefix: str = "", bucket: str | None = None, s3=None) -> dict[str, dict[str, Any]]:
    """key -> {size, etag, last_modified} for every object under prefix. bucket=None -> lake."""
    s3 = s3 or client()
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket or lake_bucket(), Prefix=prefix):
        for obj in page.get("Contents", []):
            out[obj["Key"]] = {"size": int(obj["Size"]), "etag": _etag(obj.get("ETag")),
                               "last_modified": obj.get("LastModified")}
    return out


def delete_smoke(key: str, s3=None) -> None:
    """Delete a test object; only keys under _smoke/ (nothing else in this repo deletes from R2)."""
    if not key.startswith(SMOKE_PREFIX):
        raise R2Error(f"refusing to delete {key}: only {SMOKE_PREFIX} keys may be deleted")
    (s3 or client()).delete_object(Bucket=lake_bucket(), Key=key)


# ---------------------------------------------------------------- sync
@dataclass
class SyncReport:
    uploaded: list[str] = field(default_factory=list)
    skipped: int = 0
    bytes_uploaded: int = 0
    copied: int = 0      # of uploaded: server-side copies (no bytes sent)

    def as_meta(self) -> dict:
        return {"uploaded": len(self.uploaded), "copied_in_r2": self.copied, "skipped_same_md5": self.skipped,
                "mb_uploaded": round(self.bytes_uploaded / 1e6, 2)}


def _common_prefix(keys: Iterable[str]) -> str:
    """Longest shared folder ("a/b/") of the keys, so one listing covers them all."""
    p = os.path.commonprefix(list(keys))
    return p[: p.rfind("/") + 1]


def copy(src_key: str, key: str, md5: str, s3=None) -> None:
    """Server-side copy inside the lake bucket (no upload); the copy's ETag must equal md5."""
    s3 = s3 or client()
    resp = s3.copy_object(Bucket=lake_bucket(), Key=key, CopySource={"Bucket": lake_bucket(), "Key": src_key})
    if _etag(resp.get("CopyObjectResult", {}).get("ETag")) != md5:
        raise R2Error(f"{key}: ETag after copy does not match the local md5")


def sync(pairs: list[tuple[Path, str]], immutable: bool = False, workers: int = 16, s3=None,
         remote: dict[str, dict] | None = None, copy_from: dict[str, str] | None = None) -> SyncReport:
    """Upload local files to lake keys, skipping objects whose ETag already equals the local md5.

    immutable=True (bronze, images): an existing key with different content is an error, never overwritten.
    remote: a listing to reuse (list_keys); fetched once for the common prefix when not given.
    copy_from: key -> lake key holding the same bytes; copied server-side when its ETag equals the local md5
               (remote must include those keys), uploaded otherwise.
    """
    s3 = s3 or client()
    if remote is None:
        remote = list_keys(_common_prefix(k for _, k in pairs), s3=s3)
    keys = [k for _, k in pairs]
    if len(set(keys)) != len(keys):
        raise R2Error("two local files map to the same key")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        md5s = list(pool.map(lambda p: md5_of(p[0]), pairs))
    todo, conflicts, report = [], [], SyncReport()
    for (path, key), md5 in zip(pairs, md5s):
        have = remote.get(key)
        if have is None:
            todo.append((path, key, md5))
        elif have["etag"] == md5:
            report.skipped += 1
        elif immutable:
            conflicts.append(key)
        else:
            todo.append((path, key, md5))
    if conflicts:
        raise R2Error(f"{len(conflicts)} write-once objects differ from the local file, e.g. {conflicts[:3]}; "
                      "not overwritten")

    def up(item):
        path, key, md5 = item
        src = (copy_from or {}).get(key)
        if src and remote.get(src, {}).get("etag") == md5:
            copy(src, key, md5, s3)
            return key, 0, True
        put_file(path, key, s3)
        return key, size_of(path), False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for key, size, copied in pool.map(up, todo):
            report.uploaded.append(key)
            report.bytes_uploaded += size
            report.copied += copied
    return report


def remote_status(pairs: list[tuple[Path, str]], s3=None, remote: dict[str, dict] | None = None) -> dict[str, str]:
    """key -> ok | missing | md5_differs, comparing the lake listing with the local files."""
    s3 = s3 or client()
    if remote is None:
        remote = list_keys(_common_prefix(k for _, k in pairs), s3=s3)
    out = {}
    for path, key in pairs:
        have = remote.get(key)
        out[key] = "missing" if have is None else ("ok" if have["etag"] == md5_of(path) else "md5_differs")
    return out
