#!/usr/bin/env python3
"""CLI tool สำหรับแปลงไฟล์ Parquet เป็น CSV แบบประหยัด RAM (Streaming)"""

import argparse
from pathlib import Path
import sys
import pyarrow.csv as pv_csv
import pyarrow.parquet as pq


def convert_file(
    input_path: Path,
    output_path: Path,
    delimiter: str = ",",
    batch_size: int = 100_000,
    excel_bom: bool = False,
) -> None:
  output_path.parent.mkdir(parents=True, exist_ok=True)
  parquet_file = pq.ParquetFile(input_path)
  write_options = pv_csv.WriteOptions(include_header=True, delimiter=delimiter)

  with open(output_path, "wb") as f:
    if excel_bom:
      f.write(b"\xef\xbb\xbf")  # UTF-8 BOM เพื่อให้ Excel อ่านภาษาไทยไม่เพี้ยน

    with pv_csv.CSVWriter(
        f, parquet_file.schema_arrow, write_options=write_options
    ) as writer:
      for batch in parquet_file.iter_batches(batch_size=batch_size):
        writer.write_batch(batch)


def main() -> None:
  parser = argparse.ArgumentParser(
      description="แปลงไฟล์ Parquet เป็น CSV (รองรับไฟล์ใหญ่และแปลงทั้งโฟลเดอร์)"
  )
  parser.add_argument("input", type=Path, help="พาธไฟล์ .parquet หรือโฟลเดอร์")
  parser.add_argument(
      "-o",
      "--output",
      type=Path,
      help="พาธไฟล์ .csv หรือโฟลเดอร์ปลายทาง (ค่าเริ่มต้น: ชื่อเดียวกับต้นฉบับ)",
  )
  parser.add_argument(
      "-d", "--delimiter", default=",", help="ตัวคั่นคอลัมน์ (ค่าเริ่มต้น: ',')"
  )
  parser.add_argument(
      "-b",
      "--batch-size",
      type=int,
      default=100_000,
      help="จำนวนแถวต่อรอบที่อ่าน (ค่าเริ่มต้น: 100000)",
  )
  parser.add_argument(
      "--excel",
      action="store_true",
      help="เพิ่ม UTF-8 BOM เพื่อให้เปิดภาษาไทยใน Microsoft Excel ได้ถูกต้อง",
  )

  args = parser.parse_args()

  if not args.input.exists():
    print(f"❌ ไม่พบไฟล์หรือโฟลเดอร์: {args.input}", file=sys.stderr)
    sys.exit(1)

  # กรณีส่งมาเป็นไฟล์เดี่ยว
  if args.input.is_file():
    out = args.output or args.input.with_suffix(".csv")
    convert_file(args.input, out, args.delimiter, args.batch_size, args.excel)
    print(f"✅ แปลงเสร็จแล้ว: {args.input} -> {out}")
    return

  # กรณีส่งมาเป็นโฟลเดอร์
  parquet_files = sorted(args.input.glob("*.parquet"))
  if not parquet_files:
    print(f"⚠️ ไม่พบไฟล์ .parquet ในโฟลเดอร์: {args.input}")
    return

  out_dir = args.output or args.input
  for pf in parquet_files:
    out_file = out_dir / pf.with_suffix(".csv").name
    convert_file(pf, out_file, args.delimiter, args.batch_size, args.excel)
    print(f"✅ {pf.name} -> {out_file}")


if __name__ == "__main__":
  main()
