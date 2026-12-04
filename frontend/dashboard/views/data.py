"""Appendix: raw gold tables, derived tables, and what is still waiting on the backend."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import analysis as an
from .. import config, images, ui
from ..data import load_gold
from ..i18n import T


def _status_rows(gold) -> list[list[str]]:
    ok, wait = T("พร้อม", "Ready"), T("รอ backend", "Waiting on backend")
    img_api = config.IMAGE_SOURCE == "api" and bool(config.API_BASE_URL)
    gold_api = config.GOLD_SOURCE == "api" and not gold.warnings
    has_src = "pm25_source_id" in gold.cam.columns
    return [
        [T("ตาราง gold (dim_camera, mart_camera_hourly)", "Gold tables (dim_camera, mart_camera_hourly)"),
         gold.version, ok if gold_api else T("ใช้ไฟล์ gold ในเครื่อง", "Using local gold files")],
        ["GET /api/v1/gold/manifest", config.GOLD_SOURCE, ok if gold_api else wait],
        ["mart_traffic_validation", T("มี", "present") if gold.validation is not None else T("ไม่มี", "missing"),
         ok if gold.validation is not None else wait],
        ["dim_camera.pm25_source_id / temp_source_id", T("มี", "present") if has_src else T("อนุมานจากค่าที่ซ้ำ", "inferred"),
         ok if has_src else wait],
        ["GET /api/v1/cameras/{id}/images", config.IMAGE_SOURCE, ok if img_api else T("ใช้ไฟล์ในเครื่อง", "Using local files")],
        [T("GET /api/v1/images/{id} (กรอบ + ข้อมูลโมเดล)", "GET /api/v1/images/{id} (boxes + model metadata)"),
         config.IMAGE_SOURCE, ok if img_api else T(f"รอ · มีตัวอย่าง {len(images.sample_image_ids())} ภาพ",
                                                   f"Waiting · {len(images.sample_image_ids())} sample photos")],
    ]


def _download(df: pd.DataFrame, name: str, key: str) -> None:
    st.download_button(T("ดาวน์โหลด CSV", "Download CSV"), df.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{name}.csv", mime="text/csv", key=key, icon=":material/download:")


def render() -> None:
    gold = load_gold()
    cam, hourly = gold.cam, gold.hourly
    ui.page_header(T("ภาคผนวก", "Appendix"), T("ข้อมูลดิบและสถานะการเชื่อมต่อ", "Raw data and connection status"),
                   T("ทุกกราฟคำนวณจากตารางเหล่านี้ ดาวน์โหลดไปตรวจซ้ำได้", "Every chart is computed from these tables. Download them to check."))

    ui.section(T("สถานะการเชื่อมต่อ", "Connection status"),
               T("gold = ข้อมูลสรุป (ดึงครั้งเดียวแล้ว cache) · ภาพ กรอบ และข้อมูลโมเดล = มากับภาพทีละใบ",
                 "Gold = aggregates (pulled once, cached) · photos, boxes and model metadata = per photo request"))
    ui.table([T("ส่วน", "Part"), T("ตอนนี้", "Now"), T("สถานะ", "Status")], _status_rows(gold))
    for w in gold.warnings:
        st.warning(w)

    summ = an.camera_summary(cam, hourly)
    tabs = st.tabs(["dim_camera", "mart_camera_hourly", "mart_traffic_validation",
                    T("สรุปรายกล้อง (คำนวณ)", "Per-camera summary (derived)"), T("โซนฝุ่น (คำนวณ)", "PM2.5 zones (derived)")])
    with tabs[0]:
        st.dataframe(cam, hide_index=True, height=380)
        _download(cam, "dim_camera", "dl_cam")
    with tabs[1]:
        h = hourly.copy()
        h["capture_hour"] = h["capture_hour"].astype(str)
        st.caption(f"{len(h):,} {T('แถว', 'rows')}")
        st.dataframe(h, hide_index=True, height=380)
        _download(h, "mart_camera_hourly", "dl_hourly")
    with tabs[2]:
        if gold.validation is None:
            ui.placeholder(T("<b>รอตารางนี้จาก gold</b>", "<b>Waiting for this table from gold</b>"))
        else:
            st.dataframe(gold.validation, hide_index=True, height=380)
            _download(gold.validation, "mart_traffic_validation", "dl_val")
    with tabs[3]:
        cols = ["camera_id", "location", "khet_th", "avg_car", "avg_motorcycle", "avg_bus", "avg_truck",
                "avg_total_vehicles", "weekday", "weekend", "weekend_ratio", "moto_share"]
        s = summ[cols].round(3)
        st.dataframe(s, hide_index=True, height=380)
        _download(s, "camera_summary", "dl_summ")
    with tabs[4]:
        z = an.env_zones(cam, hourly).merge(cam[["camera_id", "location", "khet_th"]], on="camera_id")
        st.caption(T("-1 = ไม่มีค่า · inferred = True แปลว่าอนุมานจากค่าที่ซ้ำกัน", "-1 = no data · inferred = True means guessed from identical values"))
        st.dataframe(z, hide_index=True, height=380)
        _download(z, "env_zones", "dl_zones")
