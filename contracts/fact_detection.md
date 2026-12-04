# Contract: `fact_image` → model → `fact_detection` (สำหรับเพื่อน DS)

Contract version 0.4.0 · schema ที่ใช้ตรวจจริงอยู่ใน `schemas.py` (`fact_image`, `fact_detection`)

## Input: `silver/fact_image.parquet` (อ่านอย่างเดียว)

1 แถวต่อ 1 ไฟล์ภาพ มี 61,319 แถว ครอบคลุม 25–31 ส.ค. 2026 ช่วง 06:00–21:01 น.

| column | type | null | ความหมาย |
|---|---|---|---|
| `image_id` | str | เฉพาะชื่อไฟล์ที่ parse ไม่ได้ | `{camera_id}_{YYYYmmddHHMMSS}` **key หลัก** |
| `camera_id` | int | ✓ | FK → `dim_camera` |
| `captured_at` | timestamp (Asia/Bangkok) | ✓ | เวลาจากชื่อไฟล์ |
| `capture_date` | date | ✓ | |
| `capture_hour` | timestamp (Asia/Bangkok) | ✓ | `captured_at` ปัดลงเป็นชั่วโมง |
| `is_night_clock` | bool | ✓ | 19:00–05:59 |
| `gap_min` | float | ✓ | ห่างจากภาพก่อนหน้าของกล้องเดียวกันกี่นาที |
| `is_valid` | bool | | **ใช้เฉพาะแถวที่เป็น `True`** |
| `reject_reason` | str | ✓ | `unparseable_name` / `unknown_camera` / `corrupt` / `blank` / `too_small` / `duplicate` |
| `brightness`, `contrast` | float | ✓ | ค่าเฉลี่ยและ std ของ grayscale (0–255) |
| `width`, `height` | int | ✓ | pixel |
| `file_bytes` | int | | |
| `dhash` | str | ✓ | perceptual hash 64 bit (hex) |
| `file_name` | str | | ชื่อไฟล์ (NFC) |
| `path` | str | | `<camera_id>/<file_name>` ใน `cctv_images/` ที่แตกจาก zip |

ชื่อไฟล์เป็นภาษาไทย ถ้าเปิดไฟล์ไม่เจอให้ normalize เป็น NFC ก่อน (`unicodedata.normalize("NFC", p)`) เพราะ macOS เก็บชื่อแบบ NFD

ใช้ `silver/dim_camera.parquet` ประกอบได้ เช่น `site_id` ใช้แบ่ง split (กล้องที่ห่างกัน ≤50 ม. มี site เดียวกัน) และ `khet_th` สำหรับเขต

## Output: `bma-cctv-landing/detection/fact_detection.parquet` (เพื่อน DS เขียน)

1 แถวต่อ (`image_id`, `model_version`)

| column | type | null | กติกา |
|---|---|---|---|
| `image_id` | str | | ต้องมีอยู่ใน `fact_image` |
| `n_car` | int | | ≥ 0 |
| `n_motorcycle` | int | | ≥ 0 |
| `n_bus` | int | | ≥ 0 |
| `n_truck` | int | | ≥ 0 |
| `mean_conf` | float | ✓ | 0–1 ค่าเฉลี่ย confidence ของ box ที่นับ เป็น null ถ้าไม่เจอรถเลย |
| `model_version` | str | | เช่น `yolov8n-ft-2026-11-25` ห้ามใช้ prefix `fake-` (DE ใช้ไว้กับข้อมูลปลอม) |

- **ต้องครอบคลุมทุกภาพที่ `is_valid = True`** ส่วนภาพที่ invalid จะใส่หรือไม่ใส่ก็ได้ แต่ DE จะตัดทิ้ง
- คอลัมน์อื่นที่ใส่เพิ่ม (เช่น latency) ไม่ผิดกติกา แต่ฝั่ง DE จะไม่อ่าน ถ้าอยากให้ใช้ต้องขอเพิ่มใน contract
- ถ้ามีหลายโมเดลให้รวมไว้ในไฟล์เดียวกัน แยกกันด้วย `model_version` แล้วบอก Pond ว่าจะใช้ version ไหนใน gold
- อัปโหลดทับทั้งไฟล์ได้ทุกครั้ง (`put_object` ทีเดียว ไม่ต้องลบก่อน) DE อ่านจาก landing อย่างเดียว ไม่เขียนกลับ

## Output: `bma-cctv-landing/detection/fact_detection_bbox.parquet` (เพื่อน DS เขียน)

1 แถวต่อ box ใช้วาดกรอบใน image API (ไม่ได้เข้า gold) ต้องมาจากรอบรันเดียวกับ `fact_detection.parquet`

| column | type | กติกา |
|---|---|---|
| `image_id` | str | ต้องมีอยู่ใน `fact_image` |
| `model_version` | str | ตรงกับใน `fact_detection.parquet` |
| `box_idx` | int | 0..n-1 ต่อภาพ ไม่ซ้ำ |
| `class` | str | `car` / `motorcycle` / `bus` / `truck` |
| `score` | float | 0–1 |
| `x1`, `y1`, `x2`, `y2` | float | pixel ในภาพต้นฉบับ มุมซ้ายบนเป็น 0,0 · `x1 < x2`, `y1 < y2` |

- จำนวน box ต่อ class ของแต่ละภาพต้องเท่ากับ `n_*` ใน `fact_detection.parquet` ไม่งั้น DE จะไม่รับทั้งไฟล์
- ภาพที่ไม่เจอรถไม่ต้องมีแถว (ดูจาก `fact_detection.parquet` ว่ารันแล้ว)

ก่อนส่ง validate `fact_detection` ได้ด้วยสำเนา `contracts/schemas.py` (ต้องติดตั้ง `pandera>=0.20`):

```python
import sys; sys.path.insert(0, "contracts")   # สำเนาจาก bma-cctv-lake/contracts/
from schemas import validate
validate("fact_detection", df)   # ถ้าผิดจะ raise และบอกทุกจุดที่ผิด
```

## คำแนะนำ (ไม่บังคับ)

- **แบ่ง train/val/test ตาม `site_id` หรือตามวัน** ห้ามสุ่มรายภาพ เพราะภาพจากกล้องเดียวกันที่ห่างกัน 10 นาทีหน้าตาแทบเหมือนกัน ถ้าสุ่มรายภาพผล test จะสูงเกินจริง
- ตามกฎวิชา **ห้ามใช้โมเดลจาก take-home midterm** ต้อง train ใหม่
- ภาพกลางคืน (`is_night_clock`) มีค่า brightness เฉลี่ยต่ำกว่ากลางวันประมาณ 20 ควรรายงานผลแยกกลางวันและกลางคืน

ระหว่างที่โมเดลยังไม่เสร็จ DE ใช้ข้อมูลปลอม (`model_version = "fake-0.1"`) ที่มี schema เดียวกันไปสร้าง gold ก่อน
