# Contracts · ข้อตกลงข้อมูลที่แชร์ระหว่าง 3 repo

**Contract version: 0.3.0** · ต้นฉบับอยู่ใน repo DE (`contracts/`) ส่วนสำเนาในโฟลเดอร์ Drive มีไว้อ่านอย่างเดียว ห้ามแก้

| ไฟล์ | สำหรับ |
|---|---|
| `fact_detection.md` | เพื่อน DS: อ่าน `fact_image` และเขียน `fact_detection` |
| `gold.md` | เพื่อน frontend: อ่าน `gold/*` |
| `schemas.py` | pandera schema ของทุกตาราง ใช้ validate ก่อนเขียนหรือหลังอ่าน |
| `CHANGELOG.md` | ประวัติการเปลี่ยน contract |

## โฟลเดอร์แชร์ (Google Drive ของ Pond)

```
CCTV_share/
├── _manifest.json                  # contract_version, เวลา publish และจำนวนแถวของแต่ละตาราง
├── contracts/                      # สำเนาเอกสารชุดนี้
├── silver/
│   ├── dim_camera.parquet          # 1 แถวต่อกล้อง (100 แถว)
│   └── fact_image.parquet          # 1 แถวต่อภาพ (61,319 แถว)
├── detection/
│   └── fact_detection.parquet      # ← เพื่อน DS เขียน (มีสิทธิ์ editor เฉพาะโฟลเดอร์นี้)
└── gold/                           # ← DE เขียน, frontend อ่าน
    ├── dim_camera.parquet
    ├── mart_camera_hourly.parquet
    ├── mart_district_daily.parquet
    ├── mart_incident.parquet
    └── mart_traffic_validation.parquet
```

ภาพ CCTV **ไม่ได้**อยู่ในโฟลเดอร์นี้ ให้ใช้ `cctv_images.zip` จาก Drive ของวิชา แล้วแตก zip จะได้
`cctv_images/<camera_id>/<file_name>` ซึ่งตรงกับคอลัมน์ `path` ของ `fact_image`

## วิธีอ่าน

**Colab:** เปิดโฟลเดอร์ที่แชร์มา กด "Add shortcut to Drive" ไปไว้ใน My Drive แล้ว:

```python
from google.colab import drive
drive.mount("/content/drive")
import pandas as pd
ROOT = "/content/drive/MyDrive/CCTV_share"
fact_image = pd.read_parquet(f"{ROOT}/silver/fact_image.parquet")
```

**เครื่องตัวเอง:** ติดตั้ง Google Drive for Desktop แล้วตั้ง path ไปที่โฟลเดอร์ shortcut
(macOS: `~/Library/CloudStorage/GoogleDrive-<account>/My Drive/CCTV_share`)

## กติการ่วม

- timestamp ทุกคอลัมน์เป็นแบบ **tz-aware `Asia/Bangkok`** ถ้าเป็น naive หรือ UTC จะไม่ผ่าน validate
- key: `image_id` = `{camera_id}_{YYYYmmddHHMMSS}`, `camera_id` (int), `capture_hour` = `captured_at` ปัดลงเป็นชั่วโมง
- เขียนไฟล์แบบ atomic คือเขียนเป็น `*.tmp` ก่อนแล้วค่อย rename เพื่อไม่ให้ Drive sync ไฟล์ที่เขียนไปได้ครึ่งเดียว
- ถ้าอยากเพิ่มหรือเปลี่ยนคอลัมน์ ให้บอก Pond ก่อน ห้ามแก้ไฟล์ในโฟลเดอร์นี้เอง
