"""Helpers shared by several pages."""

from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from .i18n import T, cam_name, hh, khet_name
from .theme import DIVERGING, hex_rgb

PAGES: dict = {}  # filled by app.py so pages can link to each other
ORDER = ["camera", "where", "weekend", "groups", "pm", "data"]
UNIT = ("คัน/ภาพ", "veh/image")


def unit() -> str:
    return T(*UNIT)


def next_link(current: str) -> None:
    i = ORDER.index(current)
    if i + 1 < len(ORDER) and ORDER[i + 1] in PAGES:
        p = PAGES[ORDER[i + 1]]
        st.divider()
        st.page_link(p, label=T("ต่อไป: ", "Next: ") + p.title, icon=":material/arrow_forward:")


def div_rgb(v: float, lo: float, mid: float, hi: float, a: int = 235) -> list[int]:
    """Diverging color: lo -> DIVERGING[0], mid -> gray, hi -> DIVERGING[-1]."""
    if v != v:
        return [200, 199, 193, 140]
    if v <= mid:
        t = 0 if mid == lo else max(0.0, (v - lo) / (mid - lo)) * 2
    else:
        t = 2 + (0 if hi == mid else min(1.0, (v - mid) / (hi - mid)) * 2)
    i = min(int(t), len(DIVERGING) - 2)
    f = t - i
    c0, c1 = hex_rgb(DIVERGING[i]), hex_rgb(DIVERGING[i + 1])
    return [round(c0[k] + (c1[k] - c0[k]) * f) for k in range(3)] + [a]


def group_labels(res: dict) -> list[str]:
    """Names for the traffic-personality groups (ordered morning-heavy -> evening-heavy)."""
    prof = res["profiles"]
    if len(prof) == 3:
        return [T("สายเช้า", "Morning rush"), T("สายทั้งวัน", "All-day"), T("สายเย็น", "Evening rush")]
    return [f"{T('กลุ่ม', 'Group')} {i + 1} · {T('พีค', 'peak')} {hh(int(prof.iloc[i].idxmax()))}"
            for i in range(len(prof))]


def cam_label(row) -> str:
    return f"{int(row['camera_id'])} · {cam_name(row)} ({khet_name(row)})"


def day_options() -> dict[str, str]:
    return {"weekday": T("วันธรรมดา", "Weekdays"), "weekend": T("วันหยุด", "Weekend"), "all": T("ทุกวัน", "All days")}


def filter_day(h: pd.DataFrame, day: str) -> pd.DataFrame:
    if day == "weekday":
        return h[~h["is_weekend"]]
    if day == "weekend":
        return h[h["is_weekend"]]
    return h


def km_between(lat1, lon1, lat2, lon2):
    """Equirectangular distance in km (fine at city scale)."""
    x = (np.asarray(lon2) - np.asarray(lon1)) * 111.32 * np.cos(np.radians((np.asarray(lat1) + np.asarray(lat2)) / 2))
    y = (np.asarray(lat2) - np.asarray(lat1)) * 110.57
    return np.hypot(x, y)
