"""Story 1: where and when is traffic densest? (PyDeck 3D columns, weighted KDE, DBSCAN areas)"""

from __future__ import annotations

import pydeck as pdk
import streamlit as st

from .. import analysis as an
from .. import charts, maps, ui
from ..common import day_options, filter_day, next_link, unit
from ..data import load_gold
from ..i18n import T, cam_name, hh, khet_name, lang
from ..theme import INK, INK_2, OTHER_COLOR, SEQ_BLUE, hex_rgb, ramp_rgb

HOURS = list(range(6, 22))


@st.cache_data(show_spinner=False)
def _cam_hour(hourly, day: str):
    h = filter_day(hourly, day).dropna(subset=["avg_total_vehicles"])
    return h.groupby(["camera_id", "hour"])["avg_total_vehicles"].mean().unstack().reindex(columns=HOURS)


def _layers(cam, mat, hour: int, vmax: float, show: list[str], areas) -> list:
    df = cam[["camera_id", "latitude", "longitude", "location", "location_en", "khet_th", "khet_en"]].copy()
    df["v"] = df["camera_id"].map(mat[hour])
    df["color"] = df["v"].apply(lambda v: [200, 199, 193, 150] if v != v else ramp_rgb(v, 0, vmax, SEQ_BLUE, 235))
    df["tt1"] = df.apply(cam_name, axis=1)
    df["tt2"] = df.apply(khet_name, axis=1)
    df["tt3"] = df["v"].map(lambda v: f"{ui.f1(v)} {unit()} · {hh(hour)}")
    data = maps.clean(df, ["camera_id", "latitude", "longitude", "v", "color", "tt1", "tt2", "tt3"])

    layers = [maps.coverage(cam)]
    if "kde" in show:
        layers.append(pdk.Layer("HeatmapLayer", id="kde", data=data, get_position=["longitude", "latitude"],
                                get_weight="v", radius_pixels=70, intensity=1.1, threshold=0.04, opacity=0.55,
                                aggregation="SUM", color_range=[hex_rgb(c)[:3] for c in SEQ_BLUE[1:]]))
    if "areas" in show and areas is not None and not areas.empty:
        a = areas.copy()
        a["tt1"] = a["code"] + " · " + (a["khet_th"] if lang() == "th" else a["khet_en"])
        a["tt2"] = a["n"].map(lambda n: f"{n} {T('กล้อง', 'cameras')}")
        a["tt3"] = a["veh"].map(lambda v: f"{T('เฉลี่ยทั้งสัปดาห์', 'Week average')} {ui.f1(v)} {unit()}")
        adata = maps.clean(a, ["code", "lat", "lon", "polygon", "tt1", "tt2", "tt3"])
        layers.append(pdk.Layer("PolygonLayer", id="areas", data=adata, get_polygon="polygon", filled=True, stroked=True,
                                get_fill_color=hex_rgb(INK_2, 18), get_line_color=hex_rgb(INK_2, 210),
                                line_width_min_pixels=1.5, pickable=True))
        layers.append(pdk.Layer("TextLayer", id="area_codes", data=adata, get_position=["lon", "lat"], get_text="code",
                                get_size=14, get_color=hex_rgb(INK), get_pixel_offset=[0, -18],
                                font_weight=600, outline_width=3, outline_color=[252, 252, 251, 255],
                                font_settings={"sdf": True}))
    if "columns" in show:
        layers.append(pdk.Layer("ColumnLayer", id="cols", data=data, get_position=["longitude", "latitude"],
                                get_elevation="v", elevation_scale=60, radius=150, disk_resolution=16, extruded=True,
                                get_fill_color="color", pickable=True, auto_highlight=True,
                                highlight_color=[11, 11, 11, 80]))
    else:
        layers.append(pdk.Layer("ScatterplotLayer", id="dots", data=data, get_position=["longitude", "latitude"],
                                get_fill_color="color", get_radius=160, radius_min_pixels=3, pickable=True))
    return layers


def render() -> None:
    gold = load_gold()
    cam, hourly = gold.cam, gold.hourly
    summ = an.camera_summary(cam, hourly)
    byh = an.city_by_hour(hourly)
    wd = byh["weekday"]
    eve_h = int(wd.loc[15:20].idxmax())
    quiet_h = int(wd.idxmin())

    ui.page_header(T("เรื่องที่ 1", "Story 1"), T("รถเยอะที่ไหน เมื่อไหร่", "Where and when is traffic densest?"),
                   T("กดเล่นเพื่อดูเมือง \"หายใจ\" ตลอดวัน ความสูงของแท่ง = จำนวนรถเฉลี่ยในภาพ",
                     "Press play to watch the city \"breathe\" through the day. Column height = average vehicles per photo."))

    eps = st.session_state.get("w_eps", 1000)
    mins = st.session_state.get("w_min", 3)
    labels, areas = an.dbscan_areas(cam, summ.set_index("camera_id")["avg_total_vehicles"], eps, mins)
    n_noise = int((labels == -1).sum())

    ui.tiles([
        {"v": ui.f1(wd.loc[eve_h]), "unit": unit(), "l": T(f"พีคเย็น {hh(eve_h)} (วันธรรมดา)", f"Evening peak {hh(eve_h)} (weekdays)")},
        {"v": ui.f1(wd.loc[[7, 8]].mean()), "unit": unit(), "l": T("พีคเช้า 07:00–08:00", "Morning peak 07:00–08:00")},
        {"v": ui.f1(wd.loc[quiet_h]), "unit": unit(), "l": T(f"เงียบที่สุด {hh(quiet_h)}", f"Quietest {hh(quiet_h)}")},
        {"v": len(areas), "unit": T("ย่าน", "areas"), "l": T(f"จาก DBSCAN · กล้องเดี่ยว {n_noise} ตัว", f"from DBSCAN · {n_noise} lone cameras")},
    ])
    ui.say(T("พีคเย็นหนักกว่าพีคเช้า และย่านเมืองเก่าที่มีกล้องเยอะที่สุด กลับเป็นย่านที่รถเบาที่สุด",
             "The evening peak is heavier than the morning one, and the old town, with the most cameras, has the lightest traffic."))

    days = day_options()
    layer_opts = {"columns": T("แท่ง 3D", "3D columns"), "kde": T("KDE ถ่วงด้วยจำนวนรถ", "KDE weighted by vehicles"),
                  "areas": T("ย่าน DBSCAN", "DBSCAN areas")}
    st.session_state.setdefault("w_hour", eve_h)
    c1, c2, c3 = st.columns([1.2, 1.9, 0.9], vertical_alignment="bottom")
    with c1:
        day = st.segmented_control(T("วัน", "Days"), list(days), format_func=days.get, default="weekday",
                                   required=True, key="w_day")
    with c2:
        show = st.pills(T("ชั้นข้อมูล", "Layers"), list(layer_opts), format_func=layer_opts.get,
                        selection_mode="multi", default=["columns", "areas"], key="w_layers")
    with c3:
        playing = st.toggle(T("เล่นตลอดวัน", "Play the day"), key="w_play")

    mat = _cam_hour(hourly, day)
    vmax = float(mat.stack().quantile(0.97))

    @st.fragment(run_every=1.1 if playing else None)
    def live():
        if st.session_state.get("w_play"):
            st.session_state.w_hour = HOURS[(HOURS.index(st.session_state.w_hour) + 1) % len(HOURS)]
        hour = st.select_slider(T("ชั่วโมง", "Hour"), HOURS, key="w_hour", format_func=hh)
        m1, m2 = st.columns([1.55, 1], gap="large")
        with m1:
            deck = maps.deck(_layers(cam, mat, hour, vmax, show or [], areas),
                             maps.view(cam, zoom=11.2, pitch=48 if "columns" in (show or []) else 0, bearing=-12))
            st.pydeck_chart(deck, height=520, key="w_map")
            ui.ramp_legend(SEQ_BLUE, "0", f"{vmax:.0f}+", unit())
            st.caption(T("จุดเทา = ตำแหน่งกล้อง · พื้นที่ว่างบนแผนที่ = ไม่มีกล้อง ไม่ใช่ไม่มีรถ",
                         "Gray dots = camera locations · empty map area = no camera, not no traffic"))
        with m2:
            ui.section(T("ทั้งเมืองตลอดวัน", "The whole city through the day"),
                       T("เฉลี่ยทุกกล้อง · เส้นแนวตั้ง = ชั่วโมงบนแผนที่", "Mean of all cameras · vertical line = hour on the map"))
            series = [{"name": T("วันธรรมดา", "Weekdays"), "data": byh["weekday"].reindex(HOURS).tolist(), "color": INK},
                      {"name": T("วันหยุด", "Weekend"), "data": byh["weekend"].reindex(HOURS).tolist(), "color": OTHER_COLOR}]
            charts.show(charts.hour_lines(HOURS, series, unit(), mark_hour=hour), height=250, key="w_city")
            top = mat[hour].dropna().sort_values(ascending=False)
            by_id = cam.set_index("camera_id")
            ui.section(T(f"หนาแน่นที่สุดตอน {hh(hour)}", f"Densest at {hh(hour)}"))
            ui.table([T("กล้อง", "Camera"), T("เขต", "District"), unit()],
                     [[cam_name(by_id.loc[i]), khet_name(by_id.loc[i]), ui.f1(v)] for i, v in top.head(5).items()])

    live()

    ui.section(T("ย่านจาก DBSCAN", "Areas found by DBSCAN"),
               T(f"กลุ่มกล้องที่อยู่ห่างกันไม่เกิน {eps:,} ม. และมีอย่างน้อย {mins} ตัว เรียงจากรถหนาแน่นมากไปน้อย (เฉลี่ยทั้งสัปดาห์)",
                 f"Cameras within {eps:,} m of each other, at least {mins} per area, sorted by density (week average)"))
    a1, a2 = st.columns([1.4, 1], gap="large")
    with a1:
        if areas.empty:
            ui.placeholder(T("ไม่พบย่านด้วยค่าที่ตั้งไว้", "No areas with these settings"))
        else:
            ui.table([T("ย่าน", "Area"), T("เขตหลัก", "Main districts"), T("กล้อง", "Cameras"), unit()],
                     [[r["code"], r["khet_th"] if lang() == "th" else r["khet_en"], r["n"], ui.f1(r["veh"])]
                      for _, r in areas.iterrows()])
    with a2:
        with st.expander(T("ตั้งค่า DBSCAN", "DBSCAN settings"), expanded=False):
            st.slider(T("รัศมี eps (เมตร)", "Radius eps (m)"), 300, 2000, step=100, key="w_eps", value=1000)
            st.slider(T("จำนวนกล้องขั้นต่ำต่อย่าน", "Min cameras per area"), 2, 6, key="w_min", value=3)
            st.caption(T("ระยะคำนวณแบบ haversine บนพิกัดกล้อง", "Distance is haversine on camera coordinates"))
        st.html(f"<div class='cc-sub'>{T('กล้องรวมทั้งสัปดาห์', 'Cameras, whole week')}</div>")
        s = summ.dropna(subset=["avg_total_vehicles"]).sort_values("avg_total_vehicles", ascending=False)
        rows = [[f"#{i + 1} {cam_name(r)}", khet_name(r), ui.f1(r["avg_total_vehicles"])] for i, (_, r) in enumerate(s.head(3).iterrows())]
        r = s.iloc[-1]
        rows.append([f"#{len(s)} {cam_name(r)}", khet_name(r), ui.f1(r["avg_total_vehicles"])])
        ui.table([T("กล้อง", "Camera"), T("เขต", "District"), unit()], rows)
    ui.note(T("<b>ระวัง:</b> KDE จาก 100 จุดจะบอกว่า \"กล้องอยู่ตรงไหน\" มากกว่า \"รถอยู่ตรงไหน\" จึงถ่วงน้ำหนักด้วยจำนวนรถเสมอ",
              "<b>Careful:</b> a KDE of 100 points mostly shows where the cameras are, so it is always weighted by vehicle counts."))
    next_link("where")
