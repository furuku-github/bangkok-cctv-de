"""Story 4 (climax): more traffic = more PM2.5? Zones, between-zone scatter, daily small multiples."""

from __future__ import annotations

import numpy as np
import pydeck as pdk
import streamlit as st

from .. import charts, maps, ui
from .. import analysis as an
from ..common import next_link, unit
from ..data import load_gold
from ..i18n import T, fmt_date, lang
from ..theme import INK, SEQ_BLUE, SEQ_ORANGE, hex_rgb, ramp_rgb

PM_STD = 37.5  # Thai 24-h PM2.5 standard, µg/m³
PM_UNIT = "µg/m³"


def _zone_map(cam, ps) -> None:
    zt = ps["ztab"].copy()
    lo, hi = float(zt["pm"].min()), float(zt["pm"].max())
    zt["fill"] = zt["pm"].apply(lambda v: ramp_rgb(v, lo, hi, SEQ_ORANGE[1:], 120))
    zt["line"] = zt["pm"].apply(lambda v: ramp_rgb(v, lo, hi, SEQ_ORANGE[2:], 255))
    zt["name"] = zt["name_th"] if lang() == "th" else zt["name_en"]
    zt["lon"] = zt["polygon"].map(lambda p: float(np.mean([q[0] for q in p])))
    zt["lat"] = zt["polygon"].map(lambda p: float(np.mean([q[1] for q in p])))
    zt["tt1"] = zt["code"] + " · " + zt["name"]
    zt["tt2"] = zt["pm"].map(lambda v: f"PM2.5 {v:.1f} {PM_UNIT}")
    zt["tt3"] = zt.apply(lambda r: f"{ui.f1(r['veh'])} {unit()} · {r['n']} {T('กล้อง', 'cameras')}", axis=1)
    data = maps.clean(zt, ["code", "polygon", "fill", "line", "lon", "lat", "tt1", "tt2", "tt3"])
    zones = pdk.Layer("PolygonLayer", id="zones", data=data, get_polygon="polygon", get_fill_color="fill",
                      get_line_color="line", line_width_min_pixels=1.5, stroked=True, filled=True, pickable=True,
                      auto_highlight=True, highlight_color=[11, 11, 11, 40])
    codes = pdk.Layer("TextLayer", id="codes", data=data, get_position=["lon", "lat"], get_text="code", get_size=14,
                      get_color=hex_rgb(INK), font_weight=600, outline_width=3, outline_color=[252, 252, 251, 255],
                      font_settings={"sdf": True})
    z = ps["zones"].set_index("camera_id")["pm_zone"]
    c = cam[["longitude", "latitude", "camera_id"]].copy()
    c["nopm"] = c["camera_id"].map(z).fillna(-1) < 0
    c["color"] = c["nopm"].map(lambda x: [198, 47, 48, 255] if x else [82, 81, 78, 200])
    dots = pdk.Layer("ScatterplotLayer", id="cams", data=maps.clean(c, ["longitude", "latitude", "color"]),
                     get_position=["longitude", "latitude"], get_fill_color="color", get_radius=60,
                     radius_min_pixels=2, radius_max_pixels=5, pickable=False)
    st.pydeck_chart(maps.deck([zones, dots, codes], maps.view(cam, zoom=10.7)), height=430, key="pm_map")
    ui.ramp_legend(SEQ_ORANGE[1:], f"{lo:.1f}", f"{hi:.1f}", f"PM2.5 {T('เฉลี่ยของโซน', 'zone mean')} ({PM_UNIT})")
    ui.legend([("#c62f30", T(f"กล้องที่ไม่มีค่าฝุ่น ({len(ps['no_pm_cams'])} ตัว)", f"Cameras without PM data ({len(ps['no_pm_cams'])})"))])


def render() -> None:
    gold = load_gold()
    cam, hourly = gold.cam, gold.hourly
    ps = an.pm_story(cam, hourly)
    zt = ps["ztab"]
    inferred = bool(ps["zones"]["inferred"].iloc[0])

    ui.page_header(T("เรื่องที่ 4 · ไคลแมกซ์", "Story 4 · Climax"), T("รถเยอะ = ฝุ่นเยอะ?", "More traffic = more PM2.5?"),
                   T("กลับมาตอบคำถามเปิด: ที่ที่รถหนาแน่น และชั่วโมงที่รถมาก ฝุ่นสูงกว่าหรือไม่ แล้วอุณหภูมิล่ะ?",
                     "Back to the opening question: do denser places and busier hours have more PM2.5? And temperature?"))
    ui.note(T(f"<b>ข้อจำกัดที่ต้องบอกก่อน:</b> ค่า PM2.5 มีแค่ {len(zt)} ชุด กล้องในโซนเดียวกันได้ค่าเดียวกันหมด "
              f"และกล้อง {len(ps['no_pm_cams'])} ตัวไม่มีค่าฝุ่นเลย หน่วยวิเคราะห์จึงเป็น \"{len(zt)} โซน\" ไม่ใช่ 100 กล้อง",
              f"<b>Say this first:</b> there are only {len(zt)} distinct PM2.5 series; cameras in one zone share the same value, "
              f"and {len(ps['no_pm_cams'])} cameras have no PM data. The unit of analysis is {len(zt)} zones, not 100 cameras."))
    if inferred:
        ui.badges([(T("โซนอนุมานจากค่าที่ซ้ำกัน · รอ pm25_source_id จาก gold",
                      "Zones inferred from identical values · waiting for pm25_source_id in gold"), True)])

    ui.tiles([
        {"v": f"r = {ui.r2(ps['r_between'])}", "l": T(f"ระหว่างโซน: รถหนาแน่นกว่า ฝุ่นสูงกว่า ({len(zt)} โซน, p ≈ {ps['p_between']:.2f})",
                                                  f"Between zones: denser zones are dustier ({len(zt)} zones, p ≈ {ps['p_between']:.2f})")},
        {"v": f"r = {ui.r2(ps['lags'][0])}", "l": T("ในโซนเดียวกัน: ชั่วโมงที่รถมากกว่าปกติ ฝุ่นไม่ได้สูงขึ้น",
                                                "Within a zone: busier-than-usual hours are not dustier")},
        {"v": f"r = {ui.r2(ps['r_temp_within'])}", "l": T("อุณหภูมิ: ในชั่วโมงเดียวกัน ที่ที่รถเยอะไม่ได้ร้อนกว่า",
                                                      "Temperature: in the same hour, busier spots are not warmer")},
        {"v": f"{ps['pm_min']:.1f}–{ps['pm_max']:.1f}", "unit": PM_UNIT,
         "l": T(f"ฝุ่นทั้งสัปดาห์ ต่ำกว่ามาตรฐาน {PM_STD} ทุกค่า (ฤดูฝน)", f"All week, every value below the {PM_STD} standard (rainy season)")},
    ])
    ui.say(T("ย่านที่รถหนาแน่นมีฝุ่นมากกว่า แต่ฝุ่นแต่ละวันจะสูงหรือต่ำ ขึ้นกับอากาศมากกว่าจำนวนรถ",
             "Denser areas have more PM2.5, but whether a day is dusty depends on the weather more than on traffic."))

    c1, c2 = st.columns([1.15, 1], gap="large")
    with c1:
        ui.section(T(f"{len(zt)} โซนฝุ่น", f"{len(zt)} PM2.5 zones"),
                   T("กล้องที่ได้ค่าฝุ่นชุดเดียวกัน = โซนเดียวกัน", "Cameras sharing one PM2.5 series = one zone"))
        _zone_map(cam, ps)
    with c2:
        ui.section(T("ระหว่างโซน: รถ vs ฝุ่น", "Between zones: traffic vs PM2.5"),
                   T("1 จุด = 1 โซน · ขนาด = จำนวนกล้อง · เส้น = แนวโน้ม", "One dot = one zone · size = cameras · line = trend"))
        fit = tuple(np.polyfit(zt["veh"], zt["pm"], 1)) if len(zt) >= 3 else None
        pts = [{"code": r["code"], "name": r["name_th"] if lang() == "th" else r["name_en"], "x": r["veh"], "y": r["pm"],
                "n": r["n"], "tip": f"<b>{r['code']} · {r['name_th'] if lang() == 'th' else r['name_en']}</b><br/>"
                                    f"{ui.f1(r['veh'])} {unit()}<br/>PM2.5 {r['pm']:.1f} {PM_UNIT}<br/>{r['n']} {T('กล้อง', 'cameras')}"}
               for _, r in zt.iterrows()]
        charts.show(charts.zone_scatter(pts, T(f"รถเฉลี่ย ({unit()})", f"Mean traffic ({unit()})"), f"PM2.5 ({PM_UNIT})",
                                        fit, SEQ_ORANGE[4]), height=360, key="pm_scatter")
        hi_z, lo_z = zt.iloc[-1], zt.iloc[0]
        st.caption(T(f"สูงสุด {hi_z['code']} {hi_z['name_th']}: รถ {ui.f1(hi_z['veh'])} ฝุ่น {hi_z['pm']:.1f} · "
                     f"ต่ำสุด {lo_z['code']} {lo_z['name_th']}: รถ {ui.f1(lo_z['veh'])} ฝุ่น {lo_z['pm']:.1f}",
                     f"Highest {hi_z['code']} {hi_z['name_en']}: traffic {ui.f1(hi_z['veh'])}, PM {hi_z['pm']:.1f} · "
                     f"lowest {lo_z['code']} {lo_z['name_en']}: traffic {ui.f1(lo_z['veh'])}, PM {lo_z['pm']:.1f}"))

    daily = ps["daily"]
    labels = [fmt_date(d).rsplit(" ", 1)[0] for d in daily.index]  # "อ. 25" / "Tue 25"
    pm_vals = daily["pm"].tolist()
    hl = {int(np.nanargmin(pm_vals)), int(np.nanargmax(pm_vals))}
    ui.section(T("ตามเวลา: ฝุ่นรายวันไม่ได้ขึ้นลงตามรถ", "Over time: daily PM2.5 does not follow traffic"),
               T("สองกราฟแยกกัน (คนละหน่วย) · ตัวเลข = วันที่ฝุ่นต่ำสุดและสูงสุด",
                 "Two separate charts (different units) · labels = the lowest and highest PM2.5 days"))
    d1, d2 = st.columns(2, gap="large")
    with d1:
        st.html(f"<div class='cc-sub'>PM2.5 {T('เฉลี่ยรายวัน', 'daily mean')} ({PM_UNIT})</div>")
        charts.show(charts.day_bars(labels, pm_vals, SEQ_ORANGE[3], PM_UNIT, hl), height=240, key="pm_daily")
    with d2:
        st.html(f"<div class='cc-sub'>{T('รถเฉลี่ยรายวัน', 'Daily mean traffic')} ({unit()})</div>")
        charts.show(charts.day_bars(labels, daily["veh"].tolist(), SEQ_BLUE[4], unit(), hl), height=240, key="pm_veh")

    ui.section(T("ค่าสหสัมพันธ์ทั้งหมด", "All correlations"))
    rows = [
        [T(f"ระหว่างโซน ({len(zt)} โซน): รถเฉลี่ย vs ฝุ่นเฉลี่ย", f"Between zones ({len(zt)}): mean traffic vs mean PM2.5"),
         ui.r2(ps['r_between']), f"p ≈ {ps['p_between']:.2f}"],
    ]
    for lag, r in ps["lags"].items():
        rows.append([T(f"ในโซน: รถเกินปกติ vs ฝุ่นเกินปกติ {'' if lag == 0 else f'(ฝุ่นหน่วง {lag} ชม.)'}",
                       f"Within zone: traffic anomaly vs PM anomaly {'' if lag == 0 else f'(PM lagged {lag} h)'}"),
                     ui.r2(r), ""])
    rows.append([T("อุณหภูมิ: เทียบในชั่วโมงเดียวกัน", "Temperature: compared within the same hour"), ui.r2(ps['r_temp_within']), ""])
    rows.append([T("อุณหภูมิ: ค่าดิบ (ปนผลของเวลาในวัน)", "Temperature: raw (mixed with time of day)"), ui.r2(ps['r_temp_raw']),
                 T("หลอก: ทั้งคู่ขึ้นลงตามเวลา", "spurious: both follow the clock")])
    ui.table([T("การเปรียบเทียบ", "Comparison"), "r", ""], rows)

    ui.note(T(f"<b>ระวัง:</b> {len(zt)} จุดใน 1 สัปดาห์ ใช้ชี้แนวโน้มได้ แต่พิสูจน์เหตุและผลไม่ได้ และค่าฝุ่นของโซนสะท้อนทั้งย่าน "
              "ไม่ใช่เฉพาะถนนหน้ากล้อง ผลของรถน่าจะเห็นชัดกว่านี้ในหน้าแล้ง",
              f"<b>Careful:</b> {len(zt)} points over one week can show a trend but cannot prove cause. A zone's PM2.5 reflects the "
              "whole neighbourhood, not the road in front of the camera. The traffic effect is likely clearer in the dry season."))
    next_link("pm")
