# Contract: Gold marts (สำหรับเพื่อน frontend)

Contract version 0.3.0 · **ฉบับร่าง** ชื่อและคอลัมน์อาจเปลี่ยนก่อนถึง v1.0 (ทุกครั้งที่เปลี่ยนจะบันทึกใน CHANGELOG)
ไฟล์อยู่ที่ `gold/*.parquet` ในโฟลเดอร์แชร์ · schema ที่ใช้ตรวจจริงอยู่ใน `schemas.py`

คอลัมน์จำนวนรถ (`avg_*`, `sum_*`) มาจากไฟล์ detection ที่ทีม DS ส่ง (`model_version` อยู่ในไฟล์นั้น) ตัวเลขจะเปลี่ยนถ้าเปลี่ยนโมเดล

## `gold/dim_camera.parquet` (1 แถวต่อกล้อง, 100 แถว)

ใช้วาดหมุดบนแผนที่และทำ filter schema เหมือน `silver/dim_camera` ทุกคอลัมน์ (ดู `schemas.py`) คอลัมน์ที่ใช้บ่อยมีดังนี้:
`camera_id`, `location`, `location_detail`, `location_en`, `latitude`, `longitude`, `site_id`, `khet_th`, `khet_en`,
`khwaeng_th`, `khwaeng_en`, `image_count` (**ไม่มี `ip_address`** เพราะตัดออกโดยตั้งใจ)

มีเพิ่มจาก silver 2 คอลัมน์ บอกว่า `mart_camera_hourly` เอาค่ามาจากแหล่งไหน กล้องที่ id เท่ากันได้ค่าเท่ากันทุกชั่วโมง

| column | type | null | ความหมาย |
|---|---|---|---|
| `pm25_source_id` | str | ✓ | `station_code` ของสถานี PCD ที่ใช้เป็น `pm25` (เช่น `1BKK1012`) · null = ไม่มีสถานีที่มีข้อมูลพอในระยะ `AIR_STATION_MAX_DIST_M` (ตอนนี้ 4 กล้อง: 529, 572, 1188, 1804) |
| `temp_source_id` | str | | grid cell ของ Open-Meteo ที่ใช้เป็น `temperature_c` และ `precipitation_mm` รูปแบบ `open-meteo:<lat>,<lon>` (ทศนิยม 4 ตำแหน่ง) |

## `gold/mart_camera_hourly.parquet` (1 แถวต่อ กล้อง × ชั่วโมง)

มีแถวเฉพาะชั่วโมงที่กล้องมีภาพ (ประมาณ 06:00–21:00 น. ช่วง 25–31 ส.ค.) ถ้าชั่วโมงไหนไม่มีภาพที่ valid เลย `n_images_valid = 0` และคอลัมน์ `avg_*` เป็น null

| column | type | null | ความหมาย |
|---|---|---|---|
| `camera_id` | int | | key |
| `capture_hour` | timestamp (Asia/Bangkok) | | key, ต้นชั่วโมง |
| `site_id` | int | | |
| `khet_th` | str | | เขต |
| `n_images_valid` | int | | จำนวนภาพที่ใช้ได้ในชั่วโมงนั้น (ปกติ 5–6) |
| `avg_car`, `avg_motorcycle`, `avg_bus`, `avg_truck` | float | ✓ | จำนวนเฉลี่ยต่อภาพ |
| `avg_total_vehicles` | float | ✓ | ผลรวม 4 ประเภท |
| `sum_car`, `sum_motorcycle`, `sum_bus`, `sum_truck` | int | ✓ | จำนวนรวมทุกภาพที่ใช้ได้ในชั่วโมงนั้น (= `avg_*` × จำนวนภาพที่มีผลนับ) |
| `sum_total_vehicles` | int | ✓ | ผลรวม 4 ประเภท · **เทียบข้ามชั่วโมงหรือกล้องไม่ได้** เพราะจำนวนภาพต่างกัน (เช่น 21 น. มีภาพราว 8% ของปกติ) ใช้ `avg_*` เมื่อเทียบ และ **ไม่ใช่จำนวนรถที่ผ่านจริง** รถคันเดียวอาจอยู่ในหลายภาพ |
| `precipitation_mm` | float | ✓ | ฝนสะสมในชั่วโมงนั้น (`capture_hour` ถึง +1 ชม.) จาก grid cell ของ Open-Meteo ที่ใกล้กล้องที่สุด (reanalysis ไม่ใช่สถานีวัดจริง) |
| `rain_station_mm` | float | ✓ | ฝนสะสมในชั่วโมงนั้นจากสถานีวัดของกรมควบคุมมลพิษ (PCD) ที่ใกล้กล้องที่สุด ≤5 กม. มีสถานีที่วัดฝนได้แค่ 3 แห่ง ครอบคลุม 91/100 กล้อง **ค่าต่างจาก `precipitation_mm` ได้มาก** (correlation รายชั่วโมงประมาณ 0.16) อย่าเอามาแทนกัน |
| `temperature_c` | float | ✓ | |
| `pm25` | float | ✓ | µg/m³ จากสถานี PCD ที่ใกล้กล้องที่สุด ≤5 กม. ในชั่วโมงเดียวกัน (96/100 กล้อง ที่เหลือเป็น null) |
| `aqi` | float | ✓ | **เป็น null ทั้งหมด** PCD ไม่ได้ให้ค่า AQI ย้อนหลัง |
| `has_incident_500m` | bool | | มีเหตุใน Longdo อยู่ในรัศมี ≤500 ม. และช่วงเวลาทับกับชั่วโมงนั้น |
| `incident_categories` | str | ✓ | เรียงตามตัวอักษร คั่นด้วย comma เช่น `"accident,flood"` |
| `is_holiday` | bool | | วันหยุดสถาบันการเงิน (ธปท.) |
| `is_weekend` | bool | | |
| `is_night` | bool | | 19:00–05:59 |

## `gold/mart_district_daily.parquet` (1 แถวต่อ เขต × วัน)

ใช้ทำแผนที่ระดับเขต

| column | type | null | ความหมาย |
|---|---|---|---|
| `khet_th`, `khet_en` | str | | key (`khet_th`) |
| `date` | date | | key |
| `n_cameras` | int | | จำนวนกล้องในเขตที่มีภาพในวันนั้น |
| `n_images_valid` | int | | |
| `avg_total_vehicles` | float | ✓ | เฉลี่ยต่อภาพ ทุกกล้องในเขต |
| `peak_hour` | int | ✓ | 0–23 ชั่วโมงที่ `avg_total_vehicles` สูงสุด |
| `precipitation_mm` | float | ✓ | ฝนรวมทั้งวัน (เฉลี่ยข้ามกล้อง) |
| `pm25` | float | ✓ | ค่าเฉลี่ย 24 ชม. ของสถานีประจำกล้อง แล้วเฉลี่ยข้ามกล้องในเขต (null ถ้าไม่มีกล้องไหนในเขตมีสถานีใน 5 กม.) |
| `n_incidents` | int | | จำนวนเหตุ (ไม่ซ้ำ `eid`) ที่อยู่ ≤500 ม. จากกล้องในเขต |
| `is_holiday`, `is_weekend` | bool | | |

## `gold/mart_incident.parquet` (1 แถวต่อ เหตุ × กล้อง × ชั่วโมงสัมพัทธ์)

ปริมาณรถก่อนและหลังเกิดเหตุ สำหรับกล้องที่อยู่ในรัศมี 500 ม.

| column | type | null | ความหมาย |
|---|---|---|---|
| `eid` | int | | id เหตุจาก Longdo |
| `camera_id` | int | | |
| `distance_m` | float | | 0–500 |
| `category` | str | | `accident`, `breakdown`, `flood`, `rain_report`, `fire`, `jam`, `construction`, `diversion`, `closure`, `other` |
| `incident_start` | timestamp (Asia/Bangkok) | | |
| `rel_hour` | int | | −3 … +3 (0 = ชั่วโมงที่เกิดเหตุ) |
| `capture_hour` | timestamp (Asia/Bangkok) | | `incident_start` ปัดลงเป็นชั่วโมงแล้วบวก `rel_hour` |
| `n_images_valid` | int | | |
| `avg_total_vehicles` | float | ✓ | |

## `gold/mart_traffic_validation.parquet` (1 แถวต่อ ขาของแยก × site × metric × category)

เทียบ**สัดส่วน**รถจากการนับที่แยกของ กทม. (ม.ค.–ก.ค. 2569) กับผลโมเดล เฉพาะวันทำงาน แยกที่ห่างกล้อง ≤200 ม. (15 แยก, 12 site)
**ใช้ดูแนวโน้มเท่านั้น ไม่ใช่ accuracy ของโมเดล** เพราะคนละเดือน และ survey นับรถที่วิ่งผ่าน ส่วนกล้องนับรถที่เห็นในเฟรม
`model_share` และ `abs_diff` คิดจากโมเดลปัจจุบัน ใช้ดูแนวโน้ม truck ของโมเดลรวมกระบะและสองแถว จึงสูงกว่าของ กทม. มาก

| column | type | null | ความหมาย |
|---|---|---|---|
| `crossroads`, `road` | str | | key: แยก และถนน (ขาของแยก) |
| `site_id` | int | | key: site ของกล้องที่ใกล้แยกที่สุด |
| `n_cameras` | int | | จำนวนกล้องของ site ที่อยู่ในรัศมี 200 ม. |
| `match_dist_m` | float | | ระยะจากแยกถึงกล้องที่ใกล้ที่สุด |
| `metric` | str | | key: `vehicle_type` หรือ `period` |
| `category` | str | | key: `car`/`bus`/`truck` หรือ `07-09`/`09-17`/`17-19` |
| `survey_share` | float | ✓ | 0–1 รวมกันได้ 1 ต่อขาต่อ metric · car = เก๋ง+ตู้, bus = บัส+มินิบัส ไม่รวมสามล้อ |
| `model_share` | float | ✓ | 0–1 แบบเดียวกัน ไม่รวมมอเตอร์ไซค์ null ถ้า site ขาดข้อมูลบางชั่วโมง |
| `abs_diff` | float | ✓ | ผลต่างสัมบูรณ์ |

`period` เทียบเป็นคันต่อชั่วโมง (หารด้วย 2/8/2 ชม. แล้ว) · `model_share` เป็นค่าระดับ site จึงซ้ำกันทุกขาของแยกเดียวกัน

## ตัวอย่าง (Streamlit)

```python
import os, pandas as pd, streamlit as st
import io, requests
API = os.environ["API_BASE_URL"]       # image + gold API (api_spec.md) หรืออ่านจาก R2 ตรงตาม README.md
@st.cache_data
def load(name): return pd.read_parquet(io.BytesIO(requests.get(f"{API}/api/v1/gold/files/{name}.parquet").content))
hourly = load("mart_camera_hourly")
```
