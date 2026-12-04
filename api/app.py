"""Image + gold API for the frontend (api_spec.md v1). Thin HTTP layer over src/serving.py.

    uvicorn api.app:app --host 127.0.0.1 --port 8080        (make api)

GET /api/v1/gold/manifest                          gold snapshot: version + one entry per table
GET /api/v1/gold/files/{table}.parquet             gold table bytes
GET /api/v1/cameras/{camera_id}/images?date=&hour= image list of one camera-hour (no boxes)
GET /api/v1/images/{image_id}                      one image: URL, size, detections, counts, model
GET /api/v1/images/{image_id}/jpeg                 image bytes from IMAGES_DIR (only used when R2 is not configured)

Data source: API_DATA_SOURCE (auto = R2 lake bucket when configured, else local $DATA_DIR), see src/serving.py.
GET /healthz

Optional auth: set API_KEY and send it as the X-API-Key header. Read-only; no endpoint writes anything.
"""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
import os
from datetime import date

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from src import r2, serving

store = serving.Store()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Load the data and the R2 client before the first request (the first call is otherwise ~1 s slower)."""
    serving.mirror.refresh(force=True)
    store.get()
    if r2.enabled():
        r2.client()
    yield


app = FastAPI(title="Bangkok CCTV API", version="1", docs_url="/api/v1/docs", openapi_url="/api/v1/openapi.json",
              lifespan=lifespan)


# ---------------------------------------------------------------- errors: one envelope everywhere
def error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


@app.exception_handler(ApiError)
async def _api_error(_: Request, e: ApiError):
    return error(e.status, e.code, e.message)


@app.exception_handler(serving.NotFound)
async def _not_found(_: Request, e: serving.NotFound):
    return error(404, e.code, str(e))


@app.exception_handler(RequestValidationError)
async def _invalid(_: Request, e: RequestValidationError):
    first = e.errors()[0] if e.errors() else {}
    where = ".".join(str(x) for x in first.get("loc", [])[1:])
    return error(400, "invalid_params", f"{where}: {first.get('msg', 'invalid')}".strip(": "))


@app.exception_handler(StarletteHTTPException)
async def _http(_: Request, e: StarletteHTTPException):
    return error(e.status_code, "not_found" if e.status_code == 404 else "http_error", str(e.detail))


@app.exception_handler(Exception)
async def _internal(_: Request, e: Exception):
    return error(500, "internal_error", type(e).__name__)


def require_key(request: Request) -> None:
    want = os.environ.get("API_KEY") or ""
    if want and not hmac.compare_digest(request.headers.get("x-api-key", ""), want):
        raise ApiError(401, "unauthorized", "missing or wrong X-API-Key")


def base_url(request: Request) -> str:
    return (os.environ.get("API_PUBLIC_BASE_URL") or str(request.base_url)).rstrip("/")


# ---------------------------------------------------------------- routes
@app.get("/healthz")
def healthz():
    snap = store.get()
    return {"ok": True, "source": serving.data_source(), "images": len(snap.images),
            "processed_images": len(snap.processed), "model_version": snap.model_version}


v1 = [Depends(require_key)]


@app.get("/api/v1/gold/manifest", dependencies=v1)
def gold_manifest(request: Request):
    return JSONResponse(serving.gold_manifest(base_url(request)), headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/gold/files/{name}", dependencies=v1)
def gold_file(name: str):
    return FileResponse(serving.gold_file(name), media_type="application/vnd.apache.parquet",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/cameras/{camera_id}/images", dependencies=v1)
def camera_images(camera_id: int, date_: date = Query(alias="date"), hour: int = Query(ge=0, le=23)):
    return serving.list_images(store.get(), camera_id, date_, hour)


@app.get("/api/v1/images/{image_id}", dependencies=v1)
def image(image_id: str, request: Request):
    snap = store.get()
    tag = serving.etag(snap, image_id)
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    body = serving.get_image(snap, image_id)
    if body["image"]["url"].startswith("/"):
        body["image"]["url"] = base_url(request) + body["image"]["url"]
    # presigned URLs expire, so the response may be cached only while its URL is valid (URL_TTL_S > 1 h)
    return JSONResponse(body, headers={"Cache-Control": "public, max-age=3600", "ETag": tag})


@app.get("/api/v1/images/{image_id}/jpeg", dependencies=v1)
def image_bytes(image_id: str):
    path = serving.local_image_path(store.get(), image_id)
    if not path.is_file():
        raise serving.NotFound("image_not_found", f"No image file for {image_id}")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})
