"""Story 3: road "personalities" (similarity network + Louvain communities, network on map)."""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st

from .. import analysis as an
from .. import charts, maps, ui
from ..common import group_labels, km_between, next_link
from ..data import load_gold
from ..i18n import T, cam_name, hh, khet_name, lang
from ..theme import hex_rgb, group_color


def _mean_pair_km(pos: pd.DataFrame, ids) -> float:
    ids = [i for i in ids if i in pos.index]
    if len(ids) < 2:
        return float("nan")
    a, b = zip(*itertools.combinations(ids, 2))
    return float(np.mean(km_between(pos.loc[list(a), "latitude"], pos.loc[list(a), "longitude"],
                                    pos.loc[list(b), "latitude"], pos.loc[list(b), "longitude"])))


def _network_map(cam, res, names, focus) -> None:
    pos = cam.set_index("camera_id")[["latitude", "longitude"]]
    grp = res["group"]
    e = res["edges"].copy()
    e = e[e["a"].isin(pos.index) & e["b"].isin(pos.index)]
    e["ga"], e["gb"] = e["a"].map(grp), e["b"].map(grp)
    e = e[e["ga"] == e["gb"]]  # only links inside a group
    if focus is not None:
        e = e[e["ga"] == focus]
    # keep each camera's 2 strongest links so the map stays readable
    e = e.sort_values("w", ascending=False)
    e = e[(e.groupby("a").cumcount() < 2) | (e.groupby("b").cumcount() < 2)]
    e["src"] = e["a"].map(lambda i: [float(pos.loc[i, "longitude"]), float(pos.loc[i, "latitude"])])
    e["dst"] = e["b"].map(lambda i: [float(pos.loc[i, "longitude"]), float(pos.loc[i, "latitude"])])
    e["color"] = [hex_rgb(group_color(int(g)), 90) for g in e["ga"]]
    lines = pdk.Layer("LineLayer", id="edges", data=e[["src", "dst", "color"]], get_source_position="src",
                      get_target_position="dst", get_color="color", get_width=1.2, width_min_pixels=1)

    n = cam[["camera_id", "latitude", "longitude", "location", "location_en", "khet_th", "khet_en"]].copy()
    n["g"] = n["camera_id"].map(grp).fillna(-1).astype(int)
    alpha = n["g"].map(lambda g: 235 if focus is None or g == focus else 60)
    n["color"] = [hex_rgb(group_color(g), a) for g, a in zip(n["g"], alpha)]
    n["tt1"] = n.apply(cam_name, axis=1)
    n["tt2"] = n.apply(khet_name, axis=1)
    n["tt3"] = n["g"].map(lambda g: names[g] if 0 <= g < len(names) else "–")
    dots = pdk.Layer("ScatterplotLayer", id="nodes", data=maps.clean(n, ["longitude", "latitude", "color", "tt1", "tt2", "tt3"]),
                     get_position=["longitude", "latitude"], get_fill_color="color", get_radius=170,
                     radius_min_pixels=4, radius_max_pixels=10, stroked=True, get_line_color=[252, 252, 251, 255],
                     line_width_min_pixels=1, pickable=True, auto_highlight=True)
    layers = [dots] if focus is None else [lines, dots]  # links only for one group, or it becomes a hairball
    st.pydeck_chart(maps.deck(layers, maps.view(cam, zoom=10.9)), height=470, key="g_map")


def render() -> None:
    gold = load_gold()
    cam, hourly = gold.cam, gold.hourly
    summ = an.camera_summary(cam, hourly)

    k = st.session_state.get("g_k", 15)
    thr = st.session_state.get("g_thr", 0.3)
    resol = st.session_state.get("g_res", 0.5)
    with st.spinner(T("กำลังสร้างเครือข่าย…", "Building the network…")):
        res = an.traffic_groups(hourly, k=k, thr=thr, resolution=resol, stability_runs=50)
    names = group_labels(res)
    grp = res["group"]
    n_groups = len(res["profiles"])
    pos = cam.set_index("camera_id")[["latitude", "longitude"]]

    within = [(_mean_pair_km(pos, grp[grp == g].index), (grp == g).sum()) for g in range(n_groups)]
    w_km = np.nansum([d * (n * (n - 1) / 2) for d, n in within]) / max(1, sum(n * (n - 1) / 2 for _, n in within))
    all_km = _mean_pair_km(pos, grp.index)

    ui.page_header(T("เรื่องที่ 3", "Story 3"), T("\"บุคลิก\" ของถนน", "Road personalities"),
                   T("ถ้าจับกล้องที่มีจังหวะรถรายชั่วโมงคล้ายกันมาเชื่อมเป็นเครือข่าย จะแบ่งถนนได้กี่แบบ?",
                     "If we link cameras whose hourly rhythm looks alike, how many kinds of road appear?"))
    ui.tiles([
        {"v": n_groups, "unit": T("กลุ่ม", "groups"), "l": T("จาก Louvain community detection", "from Louvain community detection")},
        {"v": f"{res['modularity']:.2f}", "l": "Modularity"},
        {"v": f"{res['ari_mean']:.2f}", "l": T("ARI เฉลี่ย 50 รอบ (1 = ผลเหมือนกันทุกรอบ)", "Mean ARI over 50 seeds (1 = identical)")},
        {"v": f"{w_km:.1f}", "unit": T("กม.", "km"), "l": T(f"ระยะห่างกล้องกลุ่มเดียวกัน (ทุกคู่ {all_km:.1f} กม.)",
                                                          f"Distance within a group (all pairs {all_km:.1f} km)")},
    ])
    ui.say(T("ถนนสองเส้นที่อยู่คนละฝั่งเมืองอาจมีจังหวะเดียวกัน สิ่งที่กำหนดคือหน้าที่ของถนน ไม่ใช่ว่าอยู่เขตไหน",
             "Two roads on opposite sides of the city can share a rhythm: what matters is the road's job, not its district."))

    with st.expander(T("วิธีทำ (Network + Community detection)", "Method (network + community detection)")):
        st.markdown(T(
            "- **Node** = กล้อง 1 ตัว\n"
            "- **Edge** = เชื่อมกล้องที่ \"รูปทรงกราฟรายชั่วโมง\" (วันธรรมดา, normalize แล้ว) คล้ายกันที่สุด k ตัว และ correlation > r\n"
            "- **Louvain** หากลุ่มที่เชื่อมกันแน่นกว่าปกติ แล้วรันซ้ำ 50 seed เพื่อดูว่าผลนิ่งไหม (ARI)\n"
            "- ชื่อกลุ่มเป็นการตีความของเราจากรูปทรงกราฟ",
            "- **Node** = one camera\n"
            "- **Edge** = link each camera to its k most similar cameras (z-scored weekday hourly shape) when correlation > r\n"
            "- **Louvain** finds densely linked groups; rerun with 50 seeds to check stability (ARI)\n"
            "- Group names are our interpretation of the shapes"))
        p1, p2, p3 = st.columns(3)
        p1.slider(T("เพื่อนบ้าน k", "Neighbours k"), 5, 30, key="g_k", value=15)
        p2.slider(T("correlation ขั้นต่ำ r", "Min correlation r"), 0.0, 0.8, step=0.05, key="g_thr", value=0.3)
        p3.slider("Resolution", 0.3, 1.5, step=0.1, key="g_res", value=0.5)
        st.caption(T(f"เครือข่าย: {res['n_nodes']} node · {res['n_edges']} edge · จำนวนกลุ่มที่พบใน 50 รอบ: {res['n_groups_seen']}",
                     f"Network: {res['n_nodes']} nodes · {res['n_edges']} edges · group counts seen over 50 seeds: {res['n_groups_seen']}"))

    cats = [{"name": names[g], "color": group_color(g)} for g in range(n_groups)]
    deg = res["degree"]
    dmax = float(deg.max()) if len(deg) else 1.0
    by_id = cam.set_index("camera_id")
    nodes = [{"id": str(i), "name": str(i), "category": int(grp[i]), "size": 7 + 11 * np.sqrt(deg.get(i, 0) / dmax),
              "tip": f"<b>{cam_name(by_id.loc[i])}</b><br/>{khet_name(by_id.loc[i])}<br/>{names[int(grp[i])]}"}
             for i in grp.index if i in by_id.index]
    links = [{"source": str(a), "target": str(b)} for a, b in zip(res["edges"]["a"], res["edges"]["b"])]

    c1, c2 = st.columns([1.1, 1], gap="large")
    with c1:
        ui.section(T("เครือข่ายความคล้าย", "Similarity network"),
                   T("ลาก/ซูมได้ · จุดใหญ่ = เชื่อมกับกล้องอื่นมาก", "Drag and zoom · bigger node = more links"))
        charts.show(charts.force_graph(nodes, links, cats), height=440, key="g_force")
    with c2:
        ui.section(T("รูปทรงของแต่ละกลุ่ม", "Shape of each group"),
                   T("วันธรรมดา · 100 = ค่าเฉลี่ยทั้งวันของกลุ่มนั้น", "Weekdays · 100 = the group's daily average"))
        prof = res["profiles"]
        hours = [int(h) for h in prof.columns]
        series = [{"name": names[g], "data": (prof.iloc[g] / prof.iloc[g].mean() * 100).tolist(), "color": group_color(g)}
                  for g in range(n_groups)]
        charts.show(charts.hour_lines(hours, series, T("ดัชนี", "index"), y_min=None), height=300, key="g_shapes")

        rows, colors = [], []
        for g in range(n_groups):
            members = grp[grp == g].index
            s = summ[summ["camera_id"].isin(members)]
            kc = s["khet_th" if lang() == "th" else "khet_en"].value_counts()
            rows.append([names[g], len(members), hh(int(prof.iloc[g].idxmax())), f"{res['ampm'][g]:.2f}",
                         ui.pct(s["moto_share"].mean()), ", ".join(f"{k} {v}" for k, v in kc.head(2).items())])
            colors.append(group_color(g))
        ui.table([T("กลุ่ม", "Group"), T("กล้อง", "Cams"), T("พีค", "Peak"), T("เช้า/เย็น", "AM/PM"),
                  T("มอเตอร์ไซค์", "Moto"), T("เขตเด่น", "Top districts")], rows, colors, nowrap_first=True)

    ui.section(T("เครือข่ายบนแผนที่", "Network on the map"),
               T("เส้น = กล้องสองตัวในกลุ่มเดียวกันมีจังหวะคล้ายกัน · กลุ่มเดียวกันกระจายทั่วเมือง",
                 "Line = two cameras with a similar rhythm · groups spread across the city"))
    opts = [-1] + list(range(n_groups))
    focus = st.segmented_control(T("แสดง", "Show"), opts, default=-1, required=True, key="g_focus",
                                 format_func=lambda g: T("ทุกกลุ่ม", "All groups") if g == -1 else names[g])
    _network_map(cam, res, names, None if focus in (-1, None) else focus)
    ui.legend([(group_color(g), names[g]) for g in range(n_groups)])
    st.caption(T("ทุกกลุ่ม: สีของจุด = กลุ่ม · เลือกกลุ่มเดียวเพื่อดูเส้นเชื่อม (2 เส้นที่คล้ายที่สุดของแต่ละกล้อง)",
                 "All groups: dot color = group · pick one group to see its links (each camera's 2 strongest)"))

    ui.note(T("<b>ระวัง:</b> ถ้าตั้งค่าให้ละเอียดขึ้น (k น้อยลง, resolution สูงขึ้น) จะแตกได้ 4–7 กลุ่มแต่ผลไม่นิ่ง จึงใช้ 3 กลุ่ม "
              "และชื่อกลุ่มเป็นการตีความของเราเอง",
              "<b>Careful:</b> finer settings (smaller k, higher resolution) split into 4–7 groups but the result is unstable, "
              "so we keep 3. Group names are our own interpretation."))
    next_link("groups")
