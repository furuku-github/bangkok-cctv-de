"""PyDeck helpers (course: Spatial Analysis and Visualization with Python)."""

from __future__ import annotations

import pandas as pd
import pydeck as pdk

from .theme import BASEMAP, FONT, INK, LINE, SURFACE

TOOLTIP_HTML = "<b>{tt1}</b><br/>{tt2}<br/>{tt3}"
TOOLTIP_STYLE = {
    "backgroundColor": SURFACE, "color": INK, "fontSize": "12.5px", "fontFamily": FONT,
    "border": f"1px solid {LINE}", "borderRadius": "8px", "padding": "8px 10px",
    "boxShadow": "0 4px 16px rgba(0,0,0,.14)", "maxWidth": "280px",
}


def view(cam: pd.DataFrame, zoom: float = 11.3, pitch: float = 0, bearing: float = 0) -> pdk.ViewState:
    return pdk.ViewState(latitude=float(cam["latitude"].mean()), longitude=float(cam["longitude"].mean()),
                         zoom=zoom, pitch=pitch, bearing=bearing)


def deck(layers: list, view_state: pdk.ViewState, tooltip: bool = True) -> pdk.Deck:
    return pdk.Deck(layers=layers, initial_view_state=view_state, map_style=BASEMAP,
                    tooltip={"html": TOOLTIP_HTML, "style": TOOLTIP_STYLE} if tooltip else False)


def clean(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Keep only JSON-safe columns for deck.gl (no NaN, no timestamps)."""
    out = df[cols].copy()
    for c in out.columns:
        if pd.api.types.is_float_dtype(out[c]):
            out[c] = out[c].fillna(0.0)
        elif out[c].dtype == object or pd.api.types.is_string_dtype(out[c]):
            out[c] = out[c].apply(lambda v: v if isinstance(v, list) else ("" if v is None or v != v else str(v)))
    return out


def coverage(cam: pd.DataFrame, color=(120, 118, 110, 150), radius: int = 45) -> pdk.Layer:
    """Small gray dot under every camera: empty map area = no camera, not no traffic."""
    return pdk.Layer("ScatterplotLayer", id="coverage", data=clean(cam, ["longitude", "latitude"]),
                     get_position=["longitude", "latitude"], get_radius=radius, radius_min_pixels=2,
                     radius_max_pixels=5, get_fill_color=list(color), pickable=False)
