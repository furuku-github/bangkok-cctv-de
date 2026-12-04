"""Small HTML building blocks for the story pages (styles live in theme.py)."""

from __future__ import annotations

import re
from html import escape

import streamlit as st

from .theme import CLASS_COLOR, CLASSES


def page_header(kicker: str, title: str, question: str | None = None) -> None:
    q = f'<p class="cc-q">{escape(question)}</p>' if question else ""
    st.html(f'<p class="cc-kicker">{escape(kicker)}</p><h1 class="cc-title">{escape(title)}</h1>{q}')


def tiles(items: list[dict]) -> None:
    """items: {"v": value text, "unit": small text, "l": label, "dot": optional color}"""
    cells = []
    for it in items:
        dot = f'<span class="dot" style="background:{it["dot"]}"></span>' if it.get("dot") else ""
        unit = f'<small>{escape(str(it["unit"]))}</small>' if it.get("unit") else ""
        cells.append(f'<div class="cc-tile"><div class="v">{dot}{escape(str(it["v"]))}{unit}</div>'
                     f'<div class="l">{escape(it["l"])}</div></div>')
    st.html(f'<div class="cc-tiles">{"".join(cells)}</div>')


def say(text: str) -> None:
    """The one sentence the presenter should say for this story."""
    st.html(f'<div class="cc-say">“{escape(text)}”</div>')


def note(text_html: str) -> None:
    st.html(f'<div class="cc-note">{text_html}</div>')


def placeholder(text_html: str) -> None:
    st.html(f'<div class="cc-ph">{text_html}</div>')


def section(title: str, sub: str | None = None) -> None:
    s = f'<p class="cc-sub">{escape(sub)}</p>' if sub else ""
    st.html(f'<div class="cc-sec">{escape(title)}</div>{s}')


def legend(items: list[tuple[str, str]]) -> None:
    cells = "".join(f'<span><i style="background:{c}"></i>{escape(l)}</span>' for c, l in items)
    st.html(f'<div class="cc-legend">{cells}</div>')


def ramp_legend(ramp: list[str], lo: str, hi: str, title: str = "") -> None:
    grad = f"linear-gradient(90deg,{','.join(ramp)})"
    t = f"{escape(title)} " if title else ""
    st.html(f'<div class="cc-legend">{t}<span>{escape(lo)}<span class="cc-ramp" style="background:{grad}"></span>{escape(hi)}</span></div>')


def class_table(header: list[str], rows: list[list[str]], labels: dict[str, str]) -> None:
    """Per-class table; first column is a vehicle class key."""
    th = "".join(f"<th>{escape(h)}</th>" for h in header)
    body = []
    for r in rows:
        c = r[0]
        sw = f'<span class="sw" style="background:{CLASS_COLOR.get(c, "#999")}"></span>' if c in CLASSES else ""
        first = f"{sw}{escape(labels.get(c, c))}"
        body.append("<tr><td>" + first + "</td>" + "".join(f"<td>{escape(x)}</td>" for x in r[1:]) + "</tr>")
    st.html(f'<table class="cc-table"><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table>')


_NUM = re.compile(r"^\s*(r = |p ≈ |#)?[−\-+]?[\d.,]+\s*(%|×|m|km|กม\.)?\s*$|^\s*–\s*$")


def _text_cols(header: list[str], rows: list[list]) -> set[int]:
    """Columns (after the first) that hold text, not numbers: these are left-aligned."""
    return {j for j in range(1, len(header))
            if any(not _NUM.match(str(r[j])) for r in rows if j < len(r) and str(r[j]) != "")}


def _cells(r: list, text_cols: set[int], tag: str = "td") -> str:
    out = []
    for j, x in enumerate(r):
        if j == 0:
            continue
        cls = ' class="t"' if j in text_cols else ""
        out.append(f"<{tag}{cls}>{escape(str(x))}</{tag}>")
    return "".join(out)


def table(header: list[str], rows: list[list[str]], colors: list[str | None] | None = None,
          nowrap_first: bool = False) -> None:
    """Plain table; optional color swatch in front of each row's first cell."""
    tc = _text_cols(header, rows)
    th = f"<th>{escape(header[0])}</th>" + _cells(header, tc, "th")
    body = []
    for i, r in enumerate(rows):
        c = colors[i] if colors else None
        sw = f'<span class="sw" style="background:{c}"></span>' if c else ""
        nw = ' style="white-space:nowrap"' if nowrap_first else ""
        body.append(f"<tr><td{nw}>{sw}{escape(str(r[0]))}</td>" + _cells(r, tc) + "</tr>")
    st.html(f'<table class="cc-table"><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table>')


def r2(x) -> str:
    """Correlation with a real minus sign."""
    return "–" if x is None or x != x else f"{x:.2f}".replace("-", "−")


def badges_html(items: list[tuple[str, bool]]) -> str:
    return "".join(f'<span class="cc-badge{" warn" if w else ""}">{escape(t)}</span>' for t, w in items)


def badges(items: list[tuple[str, bool]]) -> None:
    st.html(badges_html(items))


def f1(x, d: int = 1) -> str:
    try:
        if x is None or x != x:
            return "–"
        return f"{x:.{d}f}"
    except (TypeError, ValueError):
        return "–"


def pct(x, d: int = 0, signed: bool = False) -> str:
    if x is None or x != x:
        return "–"
    s = f"{x * 100:+.{d}f}%" if signed else f"{x * 100:.{d}f}%"
    return s.replace("-", "−")
