"""Story 2: weekdays vs the weekend (heatmap day x hour, class change, ratio map)."""

from __future__ import annotations

import numpy as np
import pydeck as pdk
import streamlit as st

from .. import analysis as an
from .. import charts, maps, ui
from ..common import div_rgb, next_link, unit
from ..data import load_gold
from ..i18n import T, cam_name, cls_label, fmt_date, hh, khet_name
from ..theme import CLASS_COLOR, CLASSES, DIVERGING, OTHER_COLOR, SEQ_BLUE

HOURS = list(range(6, 22))
LO, MID, HI = 0.4, 1.0, 1.6


def _ratio_map(summ) -> None:
    df = summ.dropna(subset=["weekend_ratio"]).copy()
    df["color"] = df["weekend_ratio"].apply(lambda v: div_rgb(v, LO, MID, HI))
    df["r"] = 90 + 40 * np.sqrt(df["weekday"].clip(lower=0))
    df["tt1"] = df.apply(cam_name, axis=1)
    df["tt2"] = df.apply(khet_name, axis=1)
    df["tt3"] = df.apply(lambda r: T(f"วันหยุด = {r['weekend_ratio']:.2f} เท่าของวันธรรมดา",
                                     f"Weekend = {r['weekend_ratio']:.2f}× weekdays"), axis=1)
    data = maps.clean(df, ["longitude", "latitude", "color", "r", "tt1", "tt2", "tt3"])
    layer = pdk.Layer("ScatterplotLayer", id="ratio", data=data, get_position=["longitude", "latitude"],
                      get_fill_color="color", get_radius="r", radius_min_pixels=4, stroked=True,
                      get_line_color=[82, 81, 78, 160], line_width_min_pixels=0.8, pickable=True, auto_highlight=True)
    st.pydeck_chart(maps.deck([layer], maps.view(summ, zoom=10.9)), height=420, key="we_map")
    ui.ramp_legend(DIVERGING, f"{LO:.1f}× {T('ลดมาก', 'big drop')}", f"{HI:.1f}×", T("วันหยุด ÷ วันธรรมดา", "Weekend ÷ weekdays"))
    st.caption(T("สีเทา = เท่าเดิม (1.0×) · ขนาดจุด = รถวันธรรมดา", "Gray = no change (1.0×) · dot size = weekday traffic"))


def render() -> None:
    gold = load_gold()
    hourly = gold.hourly
    ws = an.weekend_stats(hourly)
    summ = an.camera_summary(gold.cam, hourly)
    byh = ws["by_hour"]
    rc = ws["ratio_class"]
    h7wd, h7we = ws["h7"]
    mid = byh.loc[[11, 12, 13]]

    ui.page_header(T("เรื่องที่ 2", "Story 2"), T("วันธรรมดา vs วันหยุด", "Weekdays vs the weekend"),
                   T("วันหยุดแค่รถน้อยลง หรือจังหวะของเมืองเปลี่ยนไปทั้งวัน?",
                     "Is the weekend just quieter, or does the city's rhythm change?"))
    ui.tiles([
        {"v": ui.pct(ws["ratio_total"] - 1, 0, True), "l": T("รถวันหยุดเทียบวันธรรมดา", "Weekend vs weekday traffic")},
        {"v": ui.pct(h7we / h7wd - 1, 0, True), "l": T(f"ตอน 07:00 ({ui.f1(h7wd)} → {ui.f1(h7we)} {unit()})",
                                                     f"At 07:00 ({ui.f1(h7wd)} → {ui.f1(h7we)} {unit()})")},
        {"v": ui.pct(rc["motorcycle"] - 1, 0, True), "l": T("มอเตอร์ไซค์ (ลดมากที่สุด)", "Motorcycles (biggest drop)"),
         "dot": CLASS_COLOR["motorcycle"]},
        {"v": f"{ui.pct(ws['moto_share'][0], 0)} → {ui.pct(ws['moto_share'][1], 1)}",
         "l": T("สัดส่วนมอเตอร์ไซค์ในภาพ", "Motorcycle share of vehicles")},
    ])
    ui.say(T("วันหยุดไม่ได้แค่รถน้อยลง แต่ชั่วโมงเร่งด่วนตอนเช้าหายไปทั้งช่วง และคนที่หายไปมากที่สุดคือคนขี่มอเตอร์ไซค์ไปทำงาน",
             "The weekend is not just quieter: the whole morning rush disappears, and commuting motorcyclists drop the most."))

    c1, c2 = st.columns([1.35, 1], gap="large")
    with c1:
        ui.section(T("ตลอดวัน", "Through the day"),
                   T(f"ช่วงเที่ยง 11:00–13:00 แทบเท่ากัน ({ui.f1(mid['weekend'].min())}–{ui.f1(mid['weekend'].max())} เทียบกับ {ui.f1(mid['weekday'].mean())})",
                     f"Midday 11:00–13:00 is almost the same ({ui.f1(mid['weekend'].min())}–{ui.f1(mid['weekend'].max())} vs {ui.f1(mid['weekday'].mean())})"))
        series = [{"name": T("วันธรรมดา", "Weekdays"), "data": byh["weekday"].reindex(HOURS).tolist(), "color": OTHER_COLOR},
                  {"name": T("วันหยุด", "Weekend"), "data": byh["weekend"].reindex(HOURS).tolist(), "color": SEQ_BLUE[4]}]
        charts.show(charts.hour_lines(HOURS, series, unit()), height=300, key="we_lines")
    with c2:
        ui.section(T("แยกประเภทรถ", "By vehicle class"), T("วันหยุดเทียบวันธรรมดา", "Weekend vs weekdays"))
        order = sorted(CLASSES, key=lambda c: rc[c])
        charts.show(charts.change_bars([cls_label(c) for c in order], [rc[c] - 1 for c in order],
                                       [CLASS_COLOR[c] for c in order]), height=200, key="we_class")
        ui.note(T("ตัวเลขรถบรรทุกให้อ่านเป็นแนวโน้ม (โมเดลนับเกินจริง)", "Read truck numbers as a trend (the model over-counts them)"))

    ui.section(T("Heatmap วัน × ชั่วโมง", "Heatmap: day × hour"),
               T("ค่าเฉลี่ยทุกกล้อง · แถบเข้ม = รถหนาแน่น · ส.–อา. แถบเช้าหายไป",
                 "Mean of all cameras · darker = denser · Sat–Sun lose the morning band"))
    m = an.date_hour_matrix(hourly).reindex(columns=HOURS)
    charts.show(charts.heatmap([hh(h) for h in HOURS], [fmt_date(d) for d in m.index], m.to_numpy().tolist(), unit()),
                height=330, key="we_heat")

    ui.section(T("แต่ละกล้องลดไม่เท่ากัน", "Each camera drops differently"))
    g1, g2 = st.columns([1.35, 1], gap="large")
    with g1:
        _ratio_map(summ)
    with g2:
        s = summ.dropna(subset=["weekend_ratio"]).sort_values("weekend_ratio")
        head = [T("กล้อง", "Camera"), T("เขต", "District"), T("วันหยุด/ธรรมดา", "Weekend/weekday")]
        st.html(f"<div class='cc-sub'><b>{T('ลดมากที่สุด', 'Biggest drop')}</b> · {T('ย่านออฟฟิศและราชการ', 'office and government areas')}</div>")
        ui.table(head, [[cam_name(r), khet_name(r), f"{r['weekend_ratio']:.2f}×"] for _, r in s.head(5).iterrows()])
        st.html(f"<div class='cc-sub' style='margin-top:14px'><b>{T('แทบไม่ลด', 'Barely changes')}</b> · {T('ย่านท่องเที่ยวและช้อปปิ้ง', 'tourist and shopping areas')}</div>")
        ui.table(head, [[cam_name(r), khet_name(r), f"{r['weekend_ratio']:.2f}×"] for _, r in s.tail(5).iloc[::-1].iterrows()])

    we_days = sorted({d for d in hourly.loc[hourly["is_weekend"], "date"].unique()})
    ui.note(T(f"<b>ระวัง:</b> มีวันหยุดแค่ {len(we_days)} วัน ({', '.join(fmt_date(d) for d in we_days)}) และไม่มีวันหยุดนักขัตฤกษ์ "
              "จึงควรเล่าเป็น \"ตัวอย่าง\" ไม่ใช่ข้อสรุปถาวร",
              f"<b>Careful:</b> only {len(we_days)} weekend days ({', '.join(fmt_date(d) for d in we_days)}) and no public holiday, "
              "so tell this as an example, not a fixed rule."))
    next_link("weekend")
