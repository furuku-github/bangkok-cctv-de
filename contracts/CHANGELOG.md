# Contracts changelog

แก้ contract เมื่อไหร่ → ขยับ `CONTRACT_VERSION` ใน `schemas.py` + เพิ่มรายการที่นี่ + แจ้ง repo ที่ได้รับผลกระทบ
(MAJOR = ลบหรือเปลี่ยนชื่อ/type คอลัมน์, MINOR = เพิ่มคอลัมน์หรือตาราง, PATCH = แก้เอกสาร)

## 0.4.0 · 2026-12-05

- `gold/dim_camera`: เพิ่ม `pm25_source_id` (str, null ได้ = ไม่มีสถานีในระยะ) และ `temp_source_id` (str) บอกแหล่งของ `pm25` และ `temperature_c` ใน `mart_camera_hourly` ใช้แทนการเดาโซนจากค่าที่ซ้ำกัน
- `silver/dim_camera` ไม่เปลี่ยน (2 คอลัมน์นี้ไม่บังคับใน schema) · ใครมีสำเนา `schemas.py` ต้องเอาฉบับใหม่ เพราะ schema เป็น strict

## 0.3.1 · 2026-12-04

- เลิกใช้โฟลเดอร์ Google Drive `CCTV_share` ข้อมูลที่แชร์อยู่บน Cloudflare R2 อย่างเดียว: DE เขียน `bma-cctv-lake` ส่วนเพื่อน DS เขียน `bma-cctv-landing/detection/` (ดู `README.md`)
- `fact_detection.md`: อธิบาย `fact_detection_bbox.parquet` (1 แถวต่อ box ใช้ใน image API) ที่ DE ตรวจและนำเข้าอยู่แล้ว
- ไม่มีการเปลี่ยนคอลัมน์หรือ type

## 0.3.0 · 2026-12-03

- `mart_camera_hourly`: เพิ่ม `sum_car`, `sum_motorcycle`, `sum_bus`, `sum_truck`, `sum_total_vehicles` (int, null ได้) = จำนวนรถรวมทุกภาพที่ใช้ได้ในชั่วโมงนั้น
  ค่ารวมขึ้นกับจำนวนภาพ (`n_images_valid`) ซึ่งไม่เท่ากันทุกชั่วโมง ใช้เทียบข้ามชั่วโมงหรือกล้องไม่ได้ ให้ใช้ `avg_*`
- ใครมีสำเนา `schemas.py` ต้องเอาฉบับใหม่ เพราะ schema เป็น strict · คอลัมน์เดิมไม่เปลี่ยน

## 0.2.0 · 2026-11-30

- `mart_camera_hourly`: เพิ่มคอลัมน์ `rain_station_mm` (ฝนจากสถานี PCD ที่ใกล้ที่สุด) ใครมีสำเนา `schemas.py` ต้องเอาฉบับใหม่ เพราะ schema เป็น strict
- `mart_camera_hourly.pm25` และ `mart_district_daily.pm25` มีค่าจริงแล้ว (PCD) ชื่อและ type เดิม ยังเป็น null ได้
- เพิ่มตาราง `gold/mart_traffic_validation` (สัดส่วนรถจากการนับของ กทม. เทียบกับโมเดล)
- `aqi` ยังเป็น null ทั้งหมด · `dim_camera`, `fact_image`, `fact_detection` ไม่เปลี่ยน

## 0.1.1 · 2026-11-17

- `gold.md`: อธิบายเพิ่มว่ามีแถวเฉพาะชั่วโมงที่มีภาพ, ความหมายของช่วงเวลาฝน และ `pm25` ยังเป็น null (ไม่มีการเปลี่ยน schema)
- gold ชุดแรกสร้างจากข้อมูลปลอม (`fake-0.1`)

## 0.1.0 · 2026-11-17

- ฉบับแรก ใช้โฟลเดอร์แชร์บน Google Drive ของ Pond แทน Postgres `warehouse`
- `silver/dim_camera`, `silver/fact_image`: ตรงกับ silver ที่รันกับภาพจริงแล้ว
- `detection/fact_detection`: key คือ (`image_id`, `model_version`) ต้องครอบคลุมทุกภาพที่ `is_valid` และ `mean_conf` เป็น null ได้
- `gold/*`: ยังเป็น**ฉบับร่าง** (`dim_camera`, `mart_camera_hourly`, `mart_district_daily`, `mart_incident`)
