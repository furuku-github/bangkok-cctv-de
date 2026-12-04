"""Opening: one camera photo with detection boxes + how far the counter can be trusted.

Photos, boxes and model metadata come from the photo API (one request per image, see
images.py). Everything else on this page comes from gold."""

from __future__ import annotations

import pydeck as pdk
import streamlit as st

from .. import analysis as an
from .. import charts, config, images, maps, ui
from ..common import cam_label, next_link, unit
from ..data import load_gold
from ..i18n import T, cam_name, cls_label, fmt_date, hh, khet_name
from ..theme import CLASS_COLOR, CLASSES, INK, OTHER_COLOR, SEQ_BLUE, hex_rgb, ramp_rgb
from ..viewer import detection_viewer

HOURS = list(range(6, 22))


def _init_state(summ, dates) -> None:
    if "cam_id" in st.session_state:
        return
    samples = images.local_hours_with_samples() if config.IMAGE_SOURCE != "api" else []
    if samples:
        cid, d, h = samples[0]
    else:
        cid = int(summ.sort_values("avg_total_vehicles", ascending=False).iloc[0]["camera_id"])
        d, h = dates[0], 17
    st.session_state.cam_id, st.session_state.cam_date, st.session_state.cam_hour = cid, d, h


def _jump(cid: int, d, h: int, image_id: str) -> None:
    st.session_state.cam_id, st.session_state.cam_date, st.session_state.cam_hour = cid, d, h
    st.session_state.want_frame = image_id


def _on_map() -> None:
    try:
        objs = st.session_state["cam_map"]["selection"]["objects"].get("cams", [])
    except (KeyError, TypeError, AttributeError):
        return
    if objs:
        st.session_state.cam_id = int(objs[0]["camera_id"])


def _camera_map(summ, cid: int) -> None:
    df = summ[["camera_id", "latitude", "longitude", "location", "location_en", "khet_th", "khet_en",
               "avg_total_vehicles"]].copy()
    vmax = float(df["avg_total_vehicles"].quantile(0.95))
    df["color"] = df["avg_total_vehicles"].apply(lambda v: ramp_rgb(v, 0, vmax, SEQ_BLUE, 225))
    df["tt1"] = df.apply(cam_name, axis=1)
    df["tt2"] = df.apply(lambda r: f"{T('กล้อง', 'Camera')} {int(r['camera_id'])} · {khet_name(r)}", axis=1)
    df["tt3"] = df["avg_total_vehicles"].map(lambda v: f"{T('เฉลี่ยทั้งสัปดาห์', 'Week average')} {ui.f1(v)} {unit()}")
    cols = ["camera_id", "latitude", "longitude", "color", "tt1", "tt2", "tt3"]
    cams = pdk.Layer("ScatterplotLayer", id="cams", data=maps.clean(df, cols), get_position=["longitude", "latitude"],
                     get_fill_color="color", get_radius=150, radius_min_pixels=4, radius_max_pixels=11,
                     stroked=True, get_line_color=[252, 252, 251, 255], line_width_min_pixels=1, pickable=True,
                     auto_highlight=True, highlight_color=[11, 11, 11, 90])
    sel = maps.clean(df[df["camera_id"] == cid], ["longitude", "latitude"])
    ring = pdk.Layer("ScatterplotLayer", id="sel", data=sel, get_position=["longitude", "latitude"], get_radius=330,
                     radius_min_pixels=10, radius_max_pixels=18, filled=False, stroked=True,
                     get_line_color=hex_rgb(INK), line_width_min_pixels=2.5, pickable=False)
    st.pydeck_chart(maps.deck([cams, ring], maps.view(summ, zoom=10.6)), height=330, key="cam_map",
                    on_select=_on_map, selection_mode="single-object")
    ui.ramp_legend(SEQ_BLUE, "0", f"{vmax:.0f}+", T("เฉลี่ยทั้งสัปดาห์", "Week average") + f" ({unit()})")
    st.caption(T("คลิกจุดบนแผนที่เพื่อเปลี่ยนกล้อง", "Click a dot to switch camera"))


def _counts_table(payload: dict, hour_row, week_row) -> None:
    counts = payload.get("counts") or {}
    has_boxes = payload.get("status") == "valid"
    rows = []
    for c in CLASSES:
        rows.append([c, str(counts.get(c, 0)) if has_boxes else "–",
                     ui.f1(hour_row.get(f"avg_{c}") if hour_row is not None else None),
                     ui.f1(week_row.get(f"avg_{c}"))])
    rows.append(["total", str(sum(counts.get(c, 0) for c in CLASSES)) if has_boxes else "–",
                 ui.f1(hour_row.get("avg_total_vehicles") if hour_row is not None else None),
                 ui.f1(week_row.get("avg_total_vehicles"))])
    labels = {c: cls_label(c) for c in CLASSES} | {"total": T("รวม", "Total")}
    ui.class_table([T("ประเภทรถ", "Class"), T("ภาพนี้", "This photo"), T("เฉลี่ยชั่วโมงนี้", "This hour avg"),
                    T("เฉลี่ยทั้งสัปดาห์", "Week avg")], rows, labels)
    st.caption(T("หน่วย: คันที่เห็นในภาพหนึ่งใบ (ความหนาแน่น ไม่ใช่จำนวนรถที่วิ่งผ่าน) · ค่าเฉลี่ยมาจาก gold",
                 "Unit: vehicles visible in one photo (density, not flow) · averages come from gold"))


def _model_box(payload: dict) -> None:
    model = payload.get("model")
    with st.expander(T("ข้อมูลโมเดลของภาพนี้", "Model metadata for this photo"), expanded=False):
        if not model:
            ui.placeholder(T("<b>รอ API รูปภาพ</b> · ชื่อโมเดล เวอร์ชัน threshold และเวลาที่ตรวจจับ จะส่งมาพร้อมภาพแต่ละใบ "
                             "(<span class='cc-mono'>GET /api/v1/images/{image_id}</span>) ไม่ได้อยู่ในไฟล์ gold",
                             "<b>Waiting for the photo API</b> · model name, version, thresholds and inference time "
                             "arrive with each photo (<span class='cc-mono'>GET /api/v1/images/{image_id}</span>), "
                             "not in the gold files"))
            return
        keys = [("name", T("โมเดล", "Model")), ("version", T("เวอร์ชัน", "Version")),
                ("conf_threshold", "Confidence threshold"), ("nms_iou_threshold", "NMS IoU threshold"),
                ("class_agnostic_nms", "Class-agnostic NMS"), ("inferred_at", T("เวลาที่ตรวจจับ", "Inferred at"))]
        ui.table([T("ฟิลด์", "Field"), T("ค่า", "Value")],
                 [[label, "–" if model.get(k) is None else str(model.get(k))] for k, label in keys])
        if model.get("class_agnostic_nms") is False:
            st.caption(T("NMS แยกตามประเภท: รถคันเดียวอาจถูกตีกรอบซ้ำเป็นรถยนต์และรถบรรทุก",
                         "Per-class NMS: one vehicle can get both a car and a truck box"))


def _source_badges(payload: dict) -> list[tuple[str, bool]]:
    src = payload.get("_source")
    if src == "sample":
        return [(T("กรอบตัวอย่างจาก export ของโมเดล · ระหว่างรอ API", "Sample boxes from a model export · until the API is live"), True)]
    if src == "local":
        return [(T("ภาพจากไฟล์ในเครื่อง · ยังไม่มีกรอบ", "Local photo · no boxes yet"), True)]
    if src == "api":
        m = payload.get("model") or {}
        return [("API", False)] + ([(f"{m.get('name', '')} {m.get('version', '')}".strip(), False)] if m else [])
    return []


def _photo_panel(gold, summ, cid: int, d, h: int) -> None:
    frames, err = images.list_images(cid, d, h)
    if err:
        ui.placeholder(T("<b>เรียกรายการภาพไม่สำเร็จ</b> · ", "<b>Could not list photos</b> · ") + f"<span class='cc-mono'>{err}</span>")
    if not frames:
        ui.placeholder(T(f"ไม่มีภาพของกล้อง {cid} ในชั่วโมงนี้", f"No photos for camera {cid} in this hour"))
        return

    ids = [f["image_id"] for f in frames]
    status = {f["image_id"]: f.get("status") for f in frames}
    when = {f["image_id"]: str(f.get("captured_at", ""))[11:16] for f in frames}
    key = f"frame_{cid}_{d}_{h}"
    want = st.session_state.pop("want_frame", None)
    if want in ids:
        st.session_state[key] = want
    elif key not in st.session_state:
        valid = [i for i in ids if status[i] == "valid"]
        st.session_state[key] = valid[0] if valid else ids[0]
    if len(ids) > 1:
        iid = st.select_slider(T("ภาพในชั่วโมงนี้", "Photo in this hour"), options=ids, key=key,
                               format_func=lambda i: when[i] + (" ●" if status[i] == "valid" else ""))
    else:
        iid = ids[0]

    payload = images.get_image(cid, iid)
    detection_viewer(payload, max_h=360)
    st.html(f"<div style='display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center'>"
            f"<span class='cc-mono'>{iid}</span>{ui.badges_html(_source_badges(payload))}</div>")
    if payload.get("_error") and payload.get("status") in ("error", "missing"):
        st.caption(payload["_error"])

    h_rows = gold.hourly[(gold.hourly["camera_id"] == cid) & (gold.hourly["date"] == d) & (gold.hourly["hour"] == h)]
    hour_row = h_rows.iloc[0] if len(h_rows) else None
    week_row = summ[summ["camera_id"] == cid].iloc[0]
    _counts_table(payload, hour_row, week_row)
    _model_box(payload)


def _profile(gold, cid: int, h: int) -> None:
    prof = an.weekday_profiles(gold.hourly)
    city = an.city_by_hour(gold.hourly)["weekday"]
    hours = [x for x in HOURS if x in prof.columns]
    me = prof.loc[cid].reindex(hours) if cid in prof.index else None
    series = [{"name": T("เฉลี่ยทั้งเมือง", "City average"), "data": city.reindex(hours).tolist(), "color": OTHER_COLOR}]
    if me is not None:
        series.append({"name": T(f"กล้อง {cid}", f"Camera {cid}"), "data": me.tolist(), "color": INK})
    ui.section(T("กล้องนี้ตลอดวัน (วันธรรมดา)", "This camera through the day (weekdays)"),
               T("เส้นแนวตั้ง = ชั่วโมงที่เลือก", "Vertical line = selected hour"))
    charts.show(charts.hour_lines(hours, series, unit(), mark_hour=h), height=250, key="cam_profile")


def _trust(gold) -> None:
    ui.section(T("ตัวนับเชื่อได้แค่ไหน", "Can we trust the counter?"),
               T("เทียบสัดส่วนรถจากโมเดลกับข้อมูลสำรวจจราจรของ กทม. ที่จุดเดียวกัน (สำรวจนับเฉพาะรถยนต์ รถเมล์ รถบรรทุก)",
                 "Model vehicle shares vs the BMA traffic survey at the same spots (the survey counts cars, buses and trucks only)"))
    if gold.validation is None or gold.validation.empty:
        ui.placeholder(T("<b>รอตาราง mart_traffic_validation จาก gold</b>",
                         "<b>Waiting for mart_traffic_validation from gold</b>"))
        return
    vs = an.validation_summary(gold.validation)
    bt, bp = vs["by_type"], vs["by_period"]
    ui.tiles([
        {"v": vs["n_sites"], "unit": T("จุด", "sites"), "l": T("จุดสำรวจที่จับคู่กับกล้องได้", "Survey sites matched to a camera")},
        {"v": f"{vs['match_m']:.0f}", "unit": "m", "l": T("ระยะจับคู่ (มัธยฐาน)", "Match distance (median)")},
        {"v": f"{ui.pct(bt.loc['car', 'model_share'])} / {ui.pct(bt.loc['car', 'survey_share'])}",
         "l": T("สัดส่วนรถยนต์ โมเดล / สำรวจ", "Car share, model / survey"), "dot": CLASS_COLOR["car"]},
        {"v": f"{ui.pct(bt.loc['truck', 'model_share'], 1)} / {ui.pct(bt.loc['truck', 'survey_share'], 1)}",
         "l": T("สัดส่วนรถบรรทุก โมเดล / สำรวจ", "Truck share, model / survey"), "dot": CLASS_COLOR["truck"]},
    ])
    survey = {"name": T("สำรวจ กทม.", "BMA survey"), "color": OTHER_COLOR}
    model = {"name": T("โมเดล", "Model"), "color": INK}
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.html(f"<div class='cc-sub'>{T('สัดส่วนตามประเภทรถ', 'Share by vehicle type')}</div>")
        cats = list(bt.index)
        charts.show(charts.paired_bars([cls_label(c) for c in cats], {**survey, "data": bt["survey_share"].tolist()},
                                       {**model, "data": bt["model_share"].tolist()}), height=230, key="val_type")
    with c2:
        st.html(f"<div class='cc-sub'>{T('สัดส่วนตามช่วงเวลา', 'Share by time of day')}</div>")
        cats = [c.replace("-", ":00–") + ":00" for c in bp.index]
        charts.show(charts.paired_bars(cats, {**survey, "data": bp["survey_share"].tolist()},
                                       {**model, "data": bp["model_share"].tolist()}), height=230, key="val_period")
    ui.note(T("<b>อ่านอย่างไร:</b> สัดส่วนรถยนต์และจังหวะเช้า–เย็นใกล้เคียงกับข้อมูลสำรวจ แต่โมเดลนับรถบรรทุกเกินจริง "
              "น่าจะเพราะบางคันถูกตีกรอบซ้ำเป็นทั้งรถยนต์และรถบรรทุก จึงเล่าตัวเลขรถบรรทุกเป็นแนวโน้มเท่านั้น",
              "<b>How to read it:</b> car share and the morning/evening split are close to the survey, but the model "
              "over-counts trucks, likely because some vehicles get both a car and a truck box. Treat truck numbers "
              "as a trend only."))


def render() -> None:
    gold = load_gold()
    summ = an.camera_summary(gold.cam, gold.hourly)
    dates = sorted(gold.hourly["date"].unique())
    _init_state(summ, dates)

    ui.page_header(T("0 · เปิดเรื่อง", "0 · Opening"),
                   T("ตัวเลขทุกตัวเริ่มจากภาพหนึ่งใบ", "Every number starts as one photo"),
                   T("คำถามของเรา: รถเยอะทำให้ฝุ่น PM2.5 สูงขึ้นจริงไหม? ก่อนตอบ มาดูว่าโมเดลนับรถจากภาพกล้องอย่างไร",
                     "Our question: does more traffic really mean more PM2.5? First, see how the model counts vehicles in a camera photo."))
    ui.tiles([
        {"v": len(gold.cam), "unit": T("กล้อง", "cameras"), "l": T(f"ใน {gold.cam['khet_th'].nunique()} เขตของกรุงเทพฯ",
                                                                  f"in {gold.cam['khet_th'].nunique()} Bangkok districts")},
        {"v": len(dates), "unit": T("วัน", "days"), "l": f"{fmt_date(dates[0], False)} – {fmt_date(dates[-1], False)} 2026 · 06:00–21:00"},
        {"v": f"{int(gold.cam['image_count'].sum()):,}", "unit": T("ภาพ", "photos"), "l": T("ถ่ายราวทุก 10 นาที", "About one every 10 minutes")},
        {"v": 4, "unit": T("ประเภท", "classes"), "l": " · ".join(cls_label(c) for c in CLASSES)},
    ])

    by_id = summ.set_index("camera_id")
    opts = sorted(summ["camera_id"].astype(int).tolist())
    c1, c2, c3 = st.columns([2.4, 1.1, 0.8])
    with c1:
        cid = st.selectbox(T("กล้อง", "Camera"), opts, key="cam_id",
                           format_func=lambda i: cam_label(by_id.loc[i].to_dict() | {"camera_id": i}))
    with c2:
        d = st.selectbox(T("วันที่", "Date"), dates, key="cam_date", format_func=fmt_date)
    with c3:
        h = st.selectbox(T("ชั่วโมง", "Hour"), HOURS, key="cam_hour", format_func=hh)

    if config.IMAGE_SOURCE != "api":
        samples = images.local_hours_with_samples()
        if samples:
            with st.container(horizontal=True, gap="small"):
                st.html(f"<span class='cc-sub'>{T('ภาพตัวอย่างที่มีกรอบ:', 'Sample photos with boxes:')}</span>")
                for i, ((scid, sd, sh), iid) in enumerate(zip(samples, images.sample_image_ids())):
                    st.button(f"{T('กล้อง', 'Cam')} {scid} · {fmt_date(sd, False)} {iid[-6:-4]}:{iid[-4:-2]}",
                              key=f"sample_{i}", on_click=_jump, args=(scid, sd, sh, iid), type="tertiary",
                              icon=":material/crop_free:")

    left, right = st.columns([1.15, 1], gap="large")
    with left:
        row = by_id.loc[cid].to_dict()
        st.html(f"<div class='cc-sec' style='margin-top:4px'>{cam_name(row)}</div>"
                f"<p class='cc-sub'>{khet_name(row)} · {fmt_date(d)} · {hh(h)}</p>")
        _photo_panel(gold, summ, cid, d, h)
    with right:
        _camera_map(summ, cid)
        _profile(gold, cid, h)

    _trust(gold)
    next_link("camera")
