# Frontend ↔ Backend API spec (v1)

Status: **implemented** in `api/app.py` + `src/serving.py`; the consumer is the dashboard in `frontend/` of this repo (`frontend/dashboard/data.py` and `images.py`). Change both sides together: `tests/test_api.py::test_frontend_contract` checks the fields the dashboard reads.

## สรุปภาษาไทย

- ข้อมูลมี 2 ช่องทาง:
  1. **ไฟล์ parquet โหลดครั้งเดียว** สำหรับกราฟทั้งหมด (gold) มีแค่ข้อมูลสรุป ไม่มี bbox และไม่มีข้อมูลโมเดล
  2. **API รูปภาพ เรียกได้หลายครั้ง** ครั้งละ 1 รูป รูปจะมาพร้อม bbox, class และข้อมูลโมเดล
- Frontend ต้องมี endpoint สำหรับ "ขอรายชื่อรูปของกล้อง X ชั่วโมง H" ด้วย เพราะ image_id มีวินาทีอยู่ข้างใน เดาเองไม่ได้
- bbox ต้องเป็น **list** (1 รูปมีหลายคัน) แต่ละกรอบต้องมี class และ confidence และต้องส่งขนาดรูป (width/height) มาด้วย
- รูปให้ browser โหลดตรงจาก R2 (public หรือ presigned URL)
- ปัญหาที่ควรแก้ใน pipeline: บางคันถูกตีกรอบซ้ำเป็นทั้ง car และ truck ทำให้นับรถบรรทุกเกินจริง

---

## 1. Overview

```
Dagster → Gold (parquet on R2) ──(1) one-time load──────────────▶ Frontend (Streamlit)
                                                                    │ cached; reloaded only when
                                                                    │ the gold version changes
Model inference → per-image results ──(2) many small requests────▶ │ one camera-hour list,
R2 silver/photo  ── image bytes, loaded by the browser directly ──▶ │ then one image at a time
```

| Channel | What | When the frontend calls it | Size |
|---|---|---|---|
| (1) Gold bundle | Aggregated tables for all charts: `dim_camera`, `mart_camera_hourly`, `mart_traffic_validation` | At startup, then a cheap version check every 10 min | about 1 MB |
| (2) Photo API | List of images for a camera-hour; one image with its detections and model metadata | Each time the user opens a camera, hour or frame | a few KB of JSON per call, plus the JPEG from R2 |

**Rule:** bounding boxes, classes, confidences and model metadata live **only** in channel (2). Gold tables keep only aggregates such as `avg_car`.

Base URL: `{API_BASE_URL}/api/v1`. All timestamps are ISO 8601 with the Bangkok offset, e.g. `2026-08-25T17:05:12+07:00`.

---

## 2. Channel 1: gold bundle (one-time load)

### `GET /api/v1/gold/manifest`

Lists the current gold snapshot. The frontend calls it at startup and then every ~10 minutes. It downloads the parquet files again only when `version` changes.

```json
{
  "version": "2026-12-04T03:00:00+07:00",
  "schema_version": 1,
  "tables": [
    {
      "name": "dim_camera",
      "url": "https://<r2-domain>/gold/2026-12-04/dim_camera.parquet",
      "rows": 100,
      "bytes": 15873,
      "sha256": "…"
    },
    { "name": "mart_camera_hourly", "url": "…", "rows": 10728, "bytes": 412345, "sha256": "…" },
    { "name": "mart_traffic_validation", "url": "…", "rows": 186, "bytes": 9876, "sha256": "…" }
  ]
}
```

- `version` must change whenever any table changes. A Dagster run timestamp or run ID is fine.
- `url` can be a public R2 URL or a presigned URL that is valid for at least 1 hour.
- Response header: `Cache-Control: no-cache`.

### Table contract

The frontend relies on these columns. **Renaming or removing one requires bumping `schema_version`.** Extra columns are fine.

**`dim_camera`**: one row per camera

| Column | Type | Notes |
|---|---|---|
| `camera_id` | int | primary key |
| `location`, `location_detail` | string | Thai |
| `location_en`, `location_detail_en` | string | nullable |
| `latitude`, `longitude` | float | WGS84 |
| `site_id` | int | |
| `khet_th`, `khet_en`, `khwaeng_th`, `khwaeng_en` | string | district / sub-district |
| `image_count` | int | |
| **`pm25_source_id`** | string | **new**: ID of the PM2.5 station or grid cell this camera was matched to (null if none) |
| **`temp_source_id`** | string | **new**: same, for temperature |

> Why the two new columns: today each camera inherits PM2.5 from one of 8 sources and temperature from one of 9. The frontend currently guesses those zones by matching identical values. An explicit ID makes the PM2.5 story exact.

**`mart_camera_hourly`**: one row per camera-hour (unchanged from today)

`camera_id`, `site_id`, `khet_th`, `capture_hour` (tz-aware), `n_images_valid`, `avg_car`, `avg_motorcycle`, `avg_bus`, `avg_truck`, `avg_total_vehicles`, `sum_*`, `precipitation_mm`, `rain_station_mm`, `temperature_c`, `pm25`, `is_holiday`, `is_weekend`, `is_night`.

- `avg_*` are the mean per-image counts over valid images in that hour. They must come from the **same model run** that serves channel 2.
- `aqi` is entirely null today: either fill it or drop it.

**`mart_traffic_validation`** (unchanged): `crossroads`, `road`, `site_id`, `n_cameras`, `match_dist_m`, `metric`, `category`, `survey_share`, `model_share`, `abs_diff`.

---

## 3. Channel 2: photo API (many requests)

### Image ID format

`{camera_id}_{YYYYMMDD}_{HHMMSS}` (Bangkok local time), for example `1028_20260825_061012`.

This matches the existing file names (`1028_แยกสะพานแดง_…_20260825_061012.jpg`), so the frontend's local placeholder already uses the same IDs.

### 3.1 `GET /api/v1/cameras/{camera_id}/images?date=YYYY-MM-DD&hour=H`

Lists the images of one camera in one hour, used for the frame slider. It contains **no boxes and no model fields**.

```json
{
  "camera_id": 1028,
  "date": "2026-08-25",
  "hour": 17,
  "images": [
    { "image_id": "1028_20260825_170055", "captured_at": "2026-08-25T17:00:55+07:00", "status": "valid" },
    { "image_id": "1028_20260825_171055", "captured_at": "2026-08-25T17:10:55+07:00", "status": "blank" }
  ]
}
```

- Sort `images` by `captured_at`, ascending.
- `status` is one of `valid`, `blank` (black or empty frame), `frozen` (identical to the previous frame) or `not_processed` (photo exists but inference hasn't run yet).
- `hour` covers 0–23. The data today covers 06–21.
- An hour with no images returns `200` with `"images": []`.

### 3.2 `GET /api/v1/images/{image_id}`

Returns one photo with its detections and model metadata. This is the only place boxes and model information appear.

```json
{
  "image_id": "1028_20260825_170055",
  "camera_id": 1028,
  "captured_at": "2026-08-25T17:00:55+07:00",
  "status": "valid",
  "image": {
    "url": "https://<r2-domain>/silver/photo/1028/1028_20260825_170055.jpg",
    "expires_at": null,
    "width": 352,
    "height": 288,
    "content_type": "image/jpeg"
  },
  "model": {
    "name": "rf-detr-large",
    "version": "2026-09-01-coco",
    "conf_threshold": 0.35,
    "nms_iou_threshold": 0.7,
    "class_agnostic_nms": true,
    "inferred_at": "2026-09-01T12:00:00+07:00"
  },
  "detections": [
    { "class": "car",        "confidence": 0.91, "bbox": { "x1": 55.1,  "y1": 185.0, "x2": 67.1,  "y2": 197.7 } },
    { "class": "motorcycle", "confidence": 0.64, "bbox": { "x1": 91.8,  "y1": 228.3, "x2": 97.2,  "y2": 239.0 } }
  ],
  "counts": { "car": 1, "motorcycle": 1, "bus": 0, "truck": 0 }
}
```

| Field | Rule |
|---|---|
| `image.url` | The browser loads it directly. A public R2 URL, or a presigned URL valid for at least 1 hour (then set `expires_at`). |
| `image.width`, `image.height` | Pixel size of the stored JPEG. **Required**: not every camera is 352×288 (camera 395 is 348×261). |
| `model` | Values here are examples. Send the real name, version and thresholds used for this image. |
| `detections` | A **list**: one entry per vehicle, sorted by `confidence` descending, already filtered by `conf_threshold`. |
| `class` | One of `car`, `motorcycle`, `bus`, `truck` (lowercase). |
| `confidence` | 0–1. |
| `bbox` | Pixel coordinates in the original image, origin at top-left, `x1 < x2`, `y1 < y2`. |
| `counts` | Per-class count of `detections`. These are the numbers that feed `avg_*` in gold. |
| non-`valid` status | `detections: []`, `counts` all zero. Still return `image` so the user can see why the frame was skipped. |

This replaces the earlier draft response `{ "img", "bbox": {x1,y1,x2,y2}, "file" }`. That draft could only describe one box and had no class.

### Errors

Every error uses the same envelope:

```json
{ "error": { "code": "image_not_found", "message": "No image 1028_20260825_999999" } }
```

| HTTP | `code` |
|---|---|
| 400 | `invalid_params` |
| 404 | `camera_not_found`, `image_not_found` |
| 5xx | `internal_error` |

---

## 4. Non-functional

- **Latency (p95):** list endpoint < 200 ms, image endpoint < 300 ms, JSON only (image bytes come from R2).
- **Caching headers:**
  - photo JSON: `Cache-Control: public, max-age=3600` plus an `ETag` that changes when the model version changes
  - JPEG on R2: `Cache-Control: public, max-age=31536000, immutable`
- **Auth (optional):** an `X-API-Key` header. The frontend reads it from the `API_KEY` environment variable.
- **CORS:** not needed for v1. The Streamlit server calls the API server-side, and the browser only loads the JPEG from R2 through an `<img>` tag. If the frontend later calls the API from the browser, allow `GET` from its origin.
- **Versioning:** a breaking change goes to `/api/v2`. Adding fields to v1 is fine.

---

## 5. Data issues to fix in the pipeline

1. **Duplicate boxes (car + truck).** The earlier artifact sample has identical boxes labeled as both `car` and `truck` (for example cameras 219 and 1112). Against the traffic survey (`mart_traffic_validation`), the model's truck share is 9.4% vs 1.1% surveyed. **Fix:** run class-agnostic NMS (keep the highest-confidence class when IoU > ~0.7), then rebuild the gold aggregates.
2. **PM2.5 and temperature source:** add `pm25_source_id` and `temp_source_id` to `dim_camera` (section 2).
3. **`aqi`** is entirely null: fill it or drop it.
4. **No PM2.5 for 4 cameras** (1804, 529, 572, 1188): keep the nulls, but say why in the source ID (e.g. `null` = no source within range).

---

## 6. How the frontend uses it

1. Startup: `GET /gold/manifest` → download the 3 parquet files → cache in memory under `version`.
2. Every ~10 min: `GET /gold/manifest` → if `version` changed, reload.
3. The user picks a camera, date and hour: `GET /cameras/{id}/images?date=&hour=` → frame slider.
4. The user picks a frame: `GET /images/{image_id}` (cached per `image_id`) → the browser loads `image.url` → the frontend draws `detections` as SVG boxes over it.

Frontend environment variables:

| Variable | Values | Default |
|---|---|---|
| `GOLD_SOURCE` | `drive` (current Google Drive sync), `local` (`data/` folder), `api` | `drive` |
| `IMAGE_SOURCE` | `local` (`cctv_images/` folder, no boxes), `api` | `local` |
| `API_BASE_URL` | e.g. `https://api.example.com` | none |
| `API_KEY` | optional | none |

## 7. Backend checklist

- [x] `GET /api/v1/gold/manifest` (lists all 5 gold tables; `url` points to `GET /api/v1/gold/files/{table}.parquet` on the API, so `sha256` always matches the bytes served)
- [x] Gold `dim_camera` with `pm25_source_id` (PCD station code, null = none in range) and `temp_source_id` (`open-meteo:<lat>,<lon>`), contract 0.4.0
- [x] `GET /api/v1/cameras/{camera_id}/images?date=&hour=`
- [x] `GET /api/v1/images/{image_id}` with the list of `detections`, `image.width/height` and `model`
- [x] Image IDs in the `{camera_id}_{YYYYMMDD}_{HHMMSS}` format (the silver form `{camera_id}_{YYYYmmddHHMMSS}` is accepted too)
- [ ] Class-agnostic NMS, then rebuild gold (model repo)
- [ ] Sample responses for one valid, one blank and one frozen image, sent to the frontend team for testing

### Implementation notes (backend v1)

- Run: `docker compose up -d api` or `make api` → `http://127.0.0.1:8080`, OpenAPI docs at `/api/v1/docs`. Local only; share with the frontend through Tailscale.
- Boxes come from `silver/fact_detection_box.parquet`, built by `make boxes` or the Dagster asset `detection_box_ingest` from the model repo's `fact_detection_bbox.parquet` on R2 landing. Ingest is refused when boxes and per-image counts disagree.
- The box model (`rfdetr-l-bma-ext-ft@1024-v1`) covers part of the images today. A valid image it has not run on returns `status: "not_processed"`. Gold still uses `rfdetr-l-coco@1024-v1`, so **`avg_*` in gold and `counts` in the photo API come from different models** until gold is rebuilt from the new run.
- `model.conf_threshold`, `nms_iou_threshold`, `class_agnostic_nms` and `inferred_at` are `null`: the model repo does not write them yet.
- `image.url`: presigned R2 URL valid 6 h (`expires_at` set), or `R2_PUBLIC_BASE_URL` if the bucket gets a public domain. Valid images come from `silver/images/`, blank and frozen ones from `bronze/images/`.
- Non-valid images return `"model": null`.
