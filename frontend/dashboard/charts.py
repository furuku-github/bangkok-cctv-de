"""ECharts option builders (rendered with streamlit-echarts).

Rules applied everywhere: one y-axis per chart (no dual axes), solid hairline grid, legend for
>= 2 series, labels only where they carry the story, every chart has a tooltip."""

from __future__ import annotations

import json
import math

from streamlit_echarts import JsCode, st_echarts

from .i18n import hh
from .theme import ECHARTS_THEME, INK, INK_2, MUTED, SEQ_BLUE, SURFACE

FMT1 = JsCode("function(v){return v==null||isNaN(v)?'–':Number(v).toFixed(1)}")


def show(option: dict, height: int = 320, key: str | None = None, on_select="ignore",
         selection_mode="points", renderer: str = "canvas"):
    return st_echarts(options=option, theme=ECHARTS_THEME, height=f"{height}px", key=key,
                      renderer=renderer, on_select=on_select, selection_mode=selection_mode)


def _legend(**kw) -> dict:
    return {"top": 0, "left": 0, "icon": "roundRect", "itemWidth": 10, "itemHeight": 10,
            "itemGap": 16, "textStyle": {"color": INK_2}, **kw}


# ------------------------------------------------------------------ lines by hour
def hour_lines(hours: list[int], series: list[dict], unit: str, mark_hour: int | None = None,
               y_min: float | None = 0, value_fmt=FMT1) -> dict:
    """series: [{"name", "data", "color", "width"?, "faint"?}]"""
    out = []
    for i, s in enumerate(series):
        faint = s.get("faint", False)
        item = {
            "type": "line", "name": s["name"], "data": [None if v != v else round(float(v), 2) for v in s["data"]],
            "symbol": "circle", "symbolSize": 7, "showSymbol": False, "connectNulls": True,
            "lineStyle": {"width": s.get("width", 2), "color": s["color"], "opacity": 0.35 if faint else 1},
            "itemStyle": {"color": s["color"], "borderColor": SURFACE, "borderWidth": 2},
            "emphasis": {"focus": "series"},
            "endLabel": {"show": not faint, "formatter": "{a}", "color": INK_2, "fontSize": 12, "distance": 6},
            "labelLayout": {"moveOverlap": "shiftY"},
            "z": 1 if faint else 3,
        }
        if faint:
            item["silent"] = True
            item["tooltip"] = {"show": False}
        out.append(item)
    if mark_hour is not None and out:
        out[0]["markLine"] = {"symbol": "none", "silent": True, "animation": False,
                              "lineStyle": {"color": INK, "type": "solid", "width": 1, "opacity": 0.5},
                              "label": {"show": False}, "data": [{"xAxis": hh(mark_hour)}]}
    named = [s["name"] for s in series if not s.get("faint")]
    return {
        "animationDuration": 400,
        "grid": {"left": 40, "right": 110, "top": 34 if len(named) > 1 else 22, "bottom": 26},
        "tooltip": {"trigger": "axis", "valueFormatter": value_fmt},
        "legend": _legend(data=named, show=len(named) > 1, left="auto", right=8),
        "xAxis": {"type": "category", "data": [hh(h) for h in hours], "boundaryGap": False,
                  "axisLabel": {"interval": "auto", "hideOverlap": True}},
        "yAxis": {"type": "value", "min": y_min, "name": unit, "nameLocation": "end",
                  "nameTextStyle": {"align": "left", "padding": [0, 0, 0, -30]}},
        "series": out,
    }


# ------------------------------------------------------------------ heatmap
def heatmap(xlabels: list[str], ylabels: list[str], rows: list[list[float]], unit: str,
            ramp: list[str] = SEQ_BLUE) -> dict:
    data, vals = [], []
    for yi, row in enumerate(rows):
        for xi, v in enumerate(row):
            if v == v and v is not None:
                data.append([xi, yi, round(float(v), 2)])
                vals.append(float(v))
    tip = JsCode(
        "function(p){var xs=" + json.dumps(xlabels, ensure_ascii=False) + ",ys=" + json.dumps(ylabels, ensure_ascii=False)
        + ";return ys[p.value[1]]+' · '+xs[p.value[0]]+'<br/><b>'+p.value[2].toFixed(1)+'</b> "
        + unit.replace("'", "") + "';}")
    return {
        "animation": False,
        "tooltip": {"position": "top", "formatter": tip},
        "grid": {"left": 92, "right": 16, "top": 8, "bottom": 66},
        "xAxis": {"type": "category", "data": xlabels, "axisLine": {"show": False}, "axisLabel": {"interval": 1}},
        "yAxis": {"type": "category", "data": ylabels, "inverse": True, "axisLine": {"show": False}},
        "visualMap": {"min": math.floor(min(vals)), "max": math.ceil(max(vals)), "calculable": False,
                      "orient": "horizontal", "left": "center", "bottom": 0, "itemWidth": 12, "itemHeight": 180,
                      "inRange": {"color": ramp}, "textStyle": {"color": INK_2}, "precision": 0,
                      "text": [f"{math.ceil(max(vals))}", f"{unit}  {math.floor(min(vals))}"], "textGap": 8},
        "series": [{"type": "heatmap", "data": data,
                    "itemStyle": {"borderColor": SURFACE, "borderWidth": 2, "borderRadius": 3},
                    "emphasis": {"itemStyle": {"borderColor": INK, "borderWidth": 1}}}],
    }


# ------------------------------------------------------------------ bars
def change_bars(labels: list[str], values: list[float], colors: list[str]) -> dict:
    """Horizontal bars of relative change (e.g. -0.37); label at the bar end."""
    data = []
    for v, c in zip(values, colors):
        neg = v < 0
        data.append({"value": round(v * 100, 1),
                     "itemStyle": {"color": c, "borderRadius": [4, 0, 0, 4] if neg else [0, 4, 4, 0]},
                     "label": {"show": True, "position": "left" if neg else "right",
                               "formatter": f"{v * 100:+.0f}%".replace("-", "−"), "color": INK, "fontWeight": 600}})
    lo = min(-5, math.floor(min(values) * 100 / 10) * 10 - 10)
    return {
        "animationDuration": 400,
        "grid": {"left": 92, "right": 24, "top": 6, "bottom": 22},
        "tooltip": {"trigger": "item", "valueFormatter": JsCode("function(v){return v.toFixed(0)+'%'}")},
        "xAxis": {"type": "value", "min": lo, "max": 5, "axisLabel": {"formatter": "{value}%"}},
        "yAxis": {"type": "category", "data": labels, "inverse": True, "axisTick": {"show": False}},
        "series": [{"type": "bar", "data": data, "barWidth": 16}],
    }


def stacked_rank(labels: list[str], series: list[dict], unit: str) -> dict:
    """Horizontal stacked bars, one row per item (already sorted). series: [{name, data, color}]"""
    out = []
    for i, s in enumerate(series):
        out.append({"type": "bar", "stack": "t", "name": s["name"], "data": [round(float(v), 2) for v in s["data"]],
                    "barWidth": 11, "itemStyle": {"color": s["color"], "borderColor": SURFACE, "borderWidth": 1,
                                                  "borderRadius": [0, 4, 4, 0] if i == len(series) - 1 else 0},
                    "emphasis": {"focus": "series"}})
    return {
        "animationDuration": 300,
        "grid": {"left": 8, "right": 18, "top": 30, "bottom": 20, "containLabel": True},
        "legend": _legend(),
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": FMT1},
        "xAxis": {"type": "value", "name": unit, "nameLocation": "end", "nameTextStyle": {"color": INK_2}},
        "yAxis": {"type": "category", "data": labels, "inverse": True,
                  "axisLabel": {"width": 210, "overflow": "truncate", "color": INK_2}},
        "series": out,
    }


def paired_bars(categories: list[str], a: dict, b: dict, unit_fmt: str = "pct") -> dict:
    """Two series side by side (reference vs measured). a/b: {name, data, color}"""
    fmt = (JsCode("function(p){return (p.value*100).toFixed(1)+'%'}") if unit_fmt == "pct" else FMT1)
    vfmt = (JsCode("function(v){return (v*100).toFixed(1)+'%'}") if unit_fmt == "pct" else FMT1)

    def ser(s):
        return {"type": "bar", "name": s["name"], "data": [round(float(v), 4) for v in s["data"]], "barWidth": 14,
                "barGap": "20%", "itemStyle": {"color": s["color"], "borderRadius": [0, 4, 4, 0]},
                "label": {"show": True, "position": "right", "formatter": fmt, "color": INK, "fontSize": 12}}
    return {
        "animationDuration": 300,
        "grid": {"left": 8, "right": 56, "top": 30, "bottom": 20, "containLabel": True},
        "legend": _legend(),
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": vfmt},
        "xAxis": {"type": "value", "axisLabel": {"formatter": JsCode("function(v){return (v*100).toFixed(0)+'%'}")}},
        "yAxis": {"type": "category", "data": categories, "inverse": True},
        "series": [ser(a), ser(b)],
    }


def day_bars(labels: list[str], values: list[float], color: str, unit: str, highlight: set[int] | None = None) -> dict:
    """One measure by day; only the highlighted bars (e.g. min and max) carry a value label."""
    hl = highlight or set()
    data = [{"value": round(float(v), 2),
             "itemStyle": {"color": color, "borderRadius": [4, 4, 0, 0], "opacity": 1 if (not hl or i in hl) else 0.55},
             "label": {"show": i in hl, "position": "top", "formatter": f"{v:.1f}", "color": INK, "fontWeight": 600}}
            for i, v in enumerate(values)]
    return {
        "animationDuration": 300,
        "grid": {"left": 36, "right": 10, "top": 28, "bottom": 24},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": FMT1},
        "xAxis": {"type": "category", "data": labels, "axisLabel": {"interval": 0}},
        "yAxis": {"type": "value", "min": 0, "name": unit, "nameLocation": "end",
                  "nameTextStyle": {"align": "left", "padding": [0, 0, 0, -26]}},
        "series": [{"type": "bar", "data": data, "barWidth": "55%"}],
    }


# ------------------------------------------------------------------ scatter
def zone_scatter(points: list[dict], x_name: str, y_name: str, fit: tuple[float, float] | None,
                 color: str) -> dict:
    """points: {code, name, x, y, n, tip}; size = number of cameras."""
    nmax = max(p["n"] for p in points) or 1
    data = [{"value": [round(p["x"], 2), round(p["y"], 2)], "name": p["code"], "tip": p["tip"],
             "symbolSize": 10 + 26 * math.sqrt(p["n"] / nmax),
             "itemStyle": {"color": color, "opacity": 0.85, "borderColor": SURFACE, "borderWidth": 2},
             "label": {"show": True, "formatter": p["code"], "position": "right", "color": INK, "fontWeight": 600}}
            for p in points]
    xs = [p["x"] for p in points]
    series = [{"type": "scatter", "data": data, "z": 3}]
    if fit:
        a, b = fit
        x0, x1 = min(xs) - 0.5, max(xs) + 0.5
        series.append({"type": "line", "data": [[x0, a * x0 + b], [x1, a * x1 + b]], "symbol": "none", "silent": True,
                       "lineStyle": {"color": MUTED, "width": 1.5}, "tooltip": {"show": False}, "z": 1})
    return {
        "animationDuration": 300,
        "grid": {"left": 46, "right": 30, "top": 26, "bottom": 40},
        "tooltip": {"trigger": "item", "formatter": JsCode("function(p){return p.data.tip||''}")},
        "xAxis": {"type": "value", "name": x_name, "nameLocation": "middle", "nameGap": 26, "scale": True,
                  "splitLine": {"show": True, "lineStyle": {"color": "#ecebe5"}}},
        "yAxis": {"type": "value", "name": y_name, "nameLocation": "end", "scale": True,
                  "nameTextStyle": {"align": "left", "padding": [0, 0, 0, -36]}},
        "series": series,
    }


# ------------------------------------------------------------------ network
def force_graph(nodes: list[dict], links: list[dict], categories: list[dict], selected: str | None = None) -> dict:
    """nodes: {id, name, category, size, tip}; categories: {name, color}"""
    data = []
    for n in nodes:
        sel = n["id"] == selected
        data.append({"id": n["id"], "name": n["name"], "category": n["category"], "symbolSize": n["size"],
                     "tip": n["tip"], "cid": n["id"],
                     "itemStyle": {"borderColor": INK if sel else SURFACE, "borderWidth": 3 if sel else 1.5}})
    return {
        "animationDurationUpdate": 600,
        "legend": [_legend(data=[c["name"] for c in categories], icon="circle")],
        "tooltip": {"formatter": JsCode("function(p){return p.dataType==='node'?p.data.tip:''}")},
        "series": [{
            "type": "graph", "layout": "force", "roam": True, "draggable": True, "top": 40,
            "force": {"repulsion": 70, "edgeLength": [25, 90], "gravity": 0.14, "friction": 0.2},
            "categories": [{"name": c["name"], "itemStyle": {"color": c["color"]}} for c in categories],
            "data": data,
            "links": links,
            "lineStyle": {"color": "source", "opacity": 0.18, "width": 0.8, "curveness": 0},
            "emphasis": {"focus": "adjacency", "lineStyle": {"width": 1.6, "opacity": 0.7}},
            "label": {"show": False},
        }],
    }
