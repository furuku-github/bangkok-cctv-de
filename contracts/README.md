# Contracts · ข้อตกลงข้อมูลที่แชร์ระหว่าง 3 repo

**Contract version: 0.3.1** · ต้นฉบับอยู่ใน repo DE (`contracts/`) ส่วนสำเนาใน R2 (`contracts/`) มีไว้อ่านอย่างเดียว ห้ามแก้

| ไฟล์ | สำหรับ |
|---|---|
| `fact_detection.md` | เพื่อน DS: อ่าน `fact_image` และเขียน `fact_detection` |
| `gold.md` | dashboard (`frontend/` ใน repo นี้) และใครก็ตามที่อ่าน `gold/*` บน R2 |
| `schemas.py` | pandera schema ของทุกตาราง ใช้ validate ก่อนเขียนหรือหลังอ่าน |
| `CHANGELOG.md` | ประวัติการเปลี่ยน contract |

## ที่เก็บข้อมูลที่แชร์ (Cloudflare R2)

ใช้ R2 อย่างเดียว (เลิกใช้โฟลเดอร์ Google Drive แล้ว) มี 2 bucket

```
bma-cctv-lake/                      # DE เขียน, ทุกคนอ่าน
├── _manifest.json                  # contract_version, เวลา publish, md5 และจำนวนแถวของแต่ละไฟล์
├── contracts/                      # สำเนาเอกสารชุดนี้
├── silver/
│   ├── dim_camera.parquet          # 1 แถวต่อกล้อง (100 แถว)
│   ├── fact_image.parquet          # 1 แถวต่อภาพ (61,319 แถว)
│   └── images/<camera_id>/<image_id>.jpg   # เฉพาะภาพที่ is_valid
├── bronze/images/<camera_id>/<file_name>   # ภาพทุกภาพตามที่ได้มา (รวมที่ถูก reject)
└── gold/                           # ← frontend อ่าน (หรือผ่าน API ใน api_spec.md)
    ├── dim_camera.parquet
    ├── mart_camera_hourly.parquet
    ├── mart_district_daily.parquet
    ├── mart_incident.parquet
    └── mart_traffic_validation.parquet

bma-cctv-landing/                   # ← เพื่อน DS เขียน, DE อ่านอย่างเดียว
└── detection/
    ├── fact_detection.parquet      # จำนวนรถต่อภาพ (fact_detection.md)
    └── fact_detection_bbox.parquet # 1 แถวต่อ box (fact_detection.md)
```

## วิธีอ่าน

ขอ key แบบอ่านอย่างเดียวจาก Pond (ห้าม commit key หรือแปะไว้ใน notebook ที่แชร์)

```python
import io, os, boto3, pandas as pd
s3 = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], region_name="auto",
                  aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
def read(key, bucket="bma-cctv-lake"):
    return pd.read_parquet(io.BytesIO(s3.get_object(Bucket=bucket, Key=key)["Body"].read()))
fact_image = read("silver/fact_image.parquet")
```

## กติการ่วม

- timestamp ทุกคอลัมน์เป็นแบบ **tz-aware `Asia/Bangkok`** ถ้าเป็น naive หรือ UTC จะไม่ผ่าน validate
- key: `image_id` = `{camera_id}_{YYYYmmddHHMMSS}`, `camera_id` (int), `capture_hour` = `captured_at` ปัดลงเป็นชั่วโมง
- เขียนไฟล์แบบ atomic คือเขียนเป็น `*.tmp` ก่อนแล้วค่อย rename หรืออัปโหลดทั้งไฟล์ทีเดียว เพื่อไม่ให้ใครอ่านไฟล์ที่เขียนไปได้ครึ่งเดียว
- ถ้าอยากเพิ่มหรือเปลี่ยนคอลัมน์ ให้บอก Pond ก่อน ห้ามแก้ไฟล์ใน lake bucket เอง
