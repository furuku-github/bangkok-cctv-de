"""Bangkok CCTV traffic & PM2.5 dashboard (entry point).

Run from this folder:  streamlit run app.py
Pages live in dashboard/views/, data loading in dashboard/data.py (gold) and dashboard/images.py (photos)."""

import streamlit as st

st.set_page_config(page_title="Bangkok CCTV · Traffic & PM2.5", page_icon=":material/traffic:", layout="wide")

from dashboard import common, config  # noqa: E402
from dashboard.data import load_gold  # noqa: E402
from dashboard.i18n import LANGS, T  # noqa: E402
from dashboard.theme import inject_css  # noqa: E402
from dashboard.views import camera, data, groups, pm, weekend, where  # noqa: E402

inject_css()

st.session_state.setdefault("lang", "th")
with st.sidebar:
    st.segmented_control("ภาษา · Language", list(LANGS), format_func=LANGS.get, key="lang", required=True)

pages = {
    "camera": st.Page(camera.render, title=T("ดูภาพกล้อง", "Camera photos"), icon=":material/photo_camera:",
                      url_path="camera", default=True),
    "where": st.Page(where.render, title=T("1 · รถเยอะที่ไหน เมื่อไหร่", "1 · Where & when"), icon=":material/map:",
                     url_path="where"),
    "weekend": st.Page(weekend.render, title=T("2 · วันธรรมดา vs วันหยุด", "2 · Weekday vs weekend"),
                       icon=":material/calendar_month:", url_path="weekend"),
    "groups": st.Page(groups.render, title=T("3 · บุคลิกของถนน", "3 · Road personalities"), icon=":material/hub:",
                      url_path="groups"),
    "pm": st.Page(pm.render, title=T("4 · รถเยอะ = ฝุ่นเยอะ?", "4 · Traffic vs PM2.5"), icon=":material/air:",
                  url_path="pm25"),
    "data": st.Page(data.render, title=T("ข้อมูลดิบ", "Raw data"), icon=":material/table_view:", url_path="data"),
}
common.PAGES.update(pages)
nav = st.navigation({
    T("เปิดเรื่อง", "Opening"): [pages["camera"]],
    T("เรื่องเล่า", "Stories"): [pages["where"], pages["weekend"], pages["groups"], pages["pm"]],
    T("ภาคผนวก", "Appendix"): [pages["data"]],
})

with st.sidebar:
    gold = load_gold()
    st.caption(T("ข้อมูล", "Data") + f": 25–31 Aug 2026 · {len(gold.cam)} " + T("กล้อง", "cameras"))
    st.caption(f"Gold: {gold.version}  \n" + T("ภาพ", "Photos") + f": {config.IMAGE_SOURCE}"
               + (f" · {config.API_BASE_URL}" if config.IMAGE_SOURCE == "api" and config.API_BASE_URL else ""))
    for w in gold.warnings:
        st.warning(w, icon=":material/warning:")

nav.run()
