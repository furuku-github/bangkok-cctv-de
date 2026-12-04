"""Thai / English UI text. Strings are written inline as T("ไทย", "English")."""

from datetime import date

import streamlit as st

LANGS = {"th": "ไทย", "en": "EN"}

_DOW = {
    "th": ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}
_MON = {
    "th": ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}
_CLASS = {
    "car": ("รถยนต์", "Car"),
    "motorcycle": ("มอเตอร์ไซค์", "Motorcycle"),
    "bus": ("รถเมล์", "Bus"),
    "truck": ("รถบรรทุก", "Truck"),
}


def lang() -> str:
    return st.session_state.get("lang", "th")


def T(th: str, en: str) -> str:
    return th if lang() == "th" else en


def fmt_date(d: date, with_dow: bool = True) -> str:
    L = lang()
    s = f"{d.day} {_MON[L][d.month - 1]}"
    return f"{_DOW[L][d.weekday()]} {s}" if with_dow else s


def dow(i: int) -> str:
    return _DOW[lang()][i]


def cls_label(c: str) -> str:
    th, en = _CLASS[c]
    return T(th, en)


def hh(h: int) -> str:
    return f"{int(h):02d}:00"


def cam_name(row) -> str:
    """Camera display name: Thai location in Thai mode, English (fallback Thai) in English mode."""
    th = str(row.get("location") or "").strip()
    en = str(row.get("location_en") or "").strip()
    if lang() == "en" and en and en not in ("-", "nan", "None"):
        return en
    return th or en


def khet_name(row) -> str:
    return str(row.get("khet_th") if lang() == "th" else (row.get("khet_en") or row.get("khet_th")))
