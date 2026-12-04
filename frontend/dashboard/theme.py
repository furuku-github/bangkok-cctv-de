"""Design tokens shared by Streamlit CSS, ECharts and PyDeck.

Chrome follows the earlier Bangkok CCTV Vehicle Viewer artifact (warm neutrals, IBM Plex).
Data colors were checked with the dataviz palette validator against SURFACE:
  vehicle classes  #257de0 #f47230 #00b894 #f2a600  -> all checks pass (adjacent pairs)
  traffic groups   #6a4ce2 #ee7fac #008a17          -> all checks pass (all pairs)
Orange/aqua/yellow/magenta sit below 3:1 on the surface, so every chart that uses them
also has direct labels or a table view.
"""

import streamlit as st

BG = "#f9f9f7"
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
LINE = "#e1e0d9"
GRID = "#ecebe5"
AXIS = "#c3c2b7"

CLASSES = ["car", "motorcycle", "bus", "truck"]
CLASS_COLOR = {"car": "#257de0", "motorcycle": "#f47230", "bus": "#00b894", "truck": "#f2a600"}

GROUP_COLOR = ["#6a4ce2", "#ee7fac", "#008a17"]
OTHER_COLOR = "#a9a8a0"

# Single-hue sequential ramps (light -> dark).
SEQ_BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
SEQ_ORANGE = ["#fde4d5", "#fbc4a3", "#f8a271", "#f47230", "#d65a1c", "#a94413", "#7a300d"]
# Diverging: blue <-> neutral gray <-> red.
DIVERGING = ["#1757ac", "#6aabf1", "#efefef", "#f08a8a", "#c62f30"]

FONT = ('"IBM Plex Sans Thai", "IBM Plex Sans", system-ui, -apple-system, '
        '"Segoe UI", "Leelawadee UI", Tahoma, sans-serif')
MONO = '"IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace'

BASEMAP = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"


def hex_rgb(h: str, a: int = 255) -> list[int]:
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [a]


def ramp_rgb(value: float, vmin: float, vmax: float, ramp: list[str], a: int = 230) -> list[int]:
    """Piecewise-linear color on a ramp; clamps outside [vmin, vmax]."""
    if vmax <= vmin or value != value:  # NaN check
        return hex_rgb(ramp[len(ramp) // 2], a)
    t = min(1.0, max(0.0, (value - vmin) / (vmax - vmin))) * (len(ramp) - 1)
    i = min(int(t), len(ramp) - 2)
    f = t - i
    c0, c1 = hex_rgb(ramp[i]), hex_rgb(ramp[i + 1])
    return [round(c0[k] + (c1[k] - c0[k]) * f) for k in range(3)] + [a]


def group_color(g: int) -> str:
    return GROUP_COLOR[g] if 0 <= g < len(GROUP_COLOR) else OTHER_COLOR


ECHARTS_THEME = {
    "color": [CLASS_COLOR[c] for c in CLASSES],
    "backgroundColor": "transparent",
    "textStyle": {"fontFamily": FONT, "color": INK_2},
    "title": {"textStyle": {"color": INK, "fontWeight": 600, "fontSize": 14},
              "subtextStyle": {"color": INK_2}},
    "legend": {"textStyle": {"color": INK_2}},
    "categoryAxis": {
        "axisLine": {"show": True, "lineStyle": {"color": AXIS}},
        "axisTick": {"show": False},
        "axisLabel": {"color": INK_2},
        "splitLine": {"show": False},
    },
    "valueAxis": {
        "axisLine": {"show": False},
        "axisTick": {"show": False},
        "axisLabel": {"color": INK_2},
        "splitLine": {"show": True, "lineStyle": {"color": GRID, "type": "solid"}},
        "nameTextStyle": {"color": INK_2},
    },
    "tooltip": {
        "backgroundColor": SURFACE,
        "borderColor": LINE,
        "textStyle": {"color": INK, "fontFamily": FONT},
        "extraCssText": "box-shadow:0 4px 16px rgba(0,0,0,.12);border-radius:8px;",
    },
}

_CSS = f"""
<style>
/* Fonts come from .streamlit/config.toml (IBM Plex Sans + IBM Plex Sans Thai). */
.block-container {{ padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1320px; }}
h1, h2, h3 {{ letter-spacing: -0.01em; color: {INK}; }}
.cc-kicker {{ color: {MUTED}; font-size: 12.5px; letter-spacing: .06em; text-transform: uppercase; margin: 0 0 2px; }}
.cc-title {{ font-size: 28px; font-weight: 600; margin: 0; line-height: 1.25; color: {INK}; }}
.cc-q {{ font-size: 17px; color: {INK_2}; margin: 6px 0 0; max-width: 72ch; }}
.cc-tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin: 14px 0 6px; }}
.cc-tile {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 12px; padding: 12px 14px; }}
.cc-tile .v {{ font-size: 26px; font-weight: 600; color: {INK}; line-height: 1.15; }}
.cc-tile .v small {{ font-size: 14px; font-weight: 500; color: {INK_2}; margin-left: 4px; }}
.cc-tile .l {{ color: {INK_2}; font-size: 13px; margin-top: 3px; line-height: 1.35; }}
.cc-tile .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; vertical-align: 0; }}
.cc-say {{ border-left: 3px solid {INK}; padding: 6px 0 6px 14px; margin: 10px 0 4px; font-size: 16px; color: {INK}; max-width: 80ch; }}
.cc-note {{ background: #fff8e6; border: 1px solid #f3dfae; border-radius: 10px; padding: 10px 14px; color: #5c4a12; font-size: 14px; margin: 6px 0 10px; }}
.cc-note b {{ color: #3d300a; }}
.cc-ph {{ background: {SURFACE}; border: 1px dashed {AXIS}; border-radius: 10px; padding: 10px 14px; color: {INK_2}; font-size: 13.5px; margin: 6px 0; }}
.cc-ph b {{ color: {INK}; }}
.cc-sec {{ font-size: 17px; font-weight: 600; color: {INK}; margin: 18px 0 2px; }}
.cc-sub {{ color: {INK_2}; font-size: 13.5px; margin: 0 0 6px; }}
.cc-legend {{ display: flex; flex-wrap: wrap; gap: 4px 14px; color: {INK_2}; font-size: 13px; margin: 4px 0; align-items: center; }}
.cc-legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }}
.cc-ramp {{ display: inline-block; width: 120px; height: 10px; border-radius: 3px; vertical-align: -1px; margin: 0 6px; }}
.cc-table {{ border-collapse: collapse; width: 100%; font-size: 13.5px; }}
.cc-table th, .cc-table td {{ text-align: right; padding: 6px 8px; border-bottom: 1px solid {LINE}; }}
.cc-table th:first-child, .cc-table td:first-child, .cc-table .t {{ text-align: left; }}
.cc-table th {{ color: {INK_2}; font-weight: 500; }}
.cc-table td {{ font-variant-numeric: tabular-nums; }}
.cc-table .sw {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 8px; vertical-align: -1px; }}
.cc-badge {{ display: inline-block; font-size: 12px; border-radius: 999px; padding: 2px 9px; border: 1px solid {LINE}; color: {INK_2}; background: {SURFACE}; margin-right: 6px; }}
.cc-badge.warn {{ border-color: #f3dfae; background: #fff8e6; color: #5c4a12; }}
.cc-mono {{ font-family: {MONO}; font-size: 12.5px; }}
[data-testid="stSidebar"] {{ background: {SURFACE}; border-right: 1px solid {LINE}; }}
</style>
"""


def inject_css() -> None:
    st.html(_CSS)
