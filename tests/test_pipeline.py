"""Unit tests for src/ pure functions. Run: pytest -q"""
from __future__ import annotations

import json
import unicodedata
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from PIL import Image
from shapely.geometry import box, mapping

from scrapers.course_dataset import (DriveFile, extract_images, find_existing, install_reference_csv,
                                     member_target, parse_folder_listing)
from src import config
from src.dim_camera import build_dim_camera, clean_en, split_location_code
from src.geo import cluster_within, pairwise_dist_m
from src.holiday import build_holiday
from src.image_metadata import build_fact_image, list_images, make_image_id, parse_filename
from scrapers.longdo import LongdoClient, scrape as longdo_scrape
from src.incident import build_incident, classify, iter_items
from src.io import latest_partition, write_once
from src.weather import build_weather_hourly


# ---------------------------------------------------------------- filename parsing
def test_parse_filename_nfc_and_nfd():
    name = "26_แยกบุคคโล-ด้านถนนเจริญนคร_รถมาจากแยกเจริญนคร_20260826_140042.jpg"
    for n in (name, unicodedata.normalize("NFD", name)):
        p = parse_filename(n)
        assert p.camera_id == 26
        assert p.captured_at == pd.Timestamp("2026-08-26 14:00:42", tz=config.TZ)
    assert make_image_id(26, p.captured_at) == "26_20260826140042"


@pytest.mark.parametrize("bad", ["x_a_b_20260826_140042.jpg", "26_a_b_2026082_140042.jpg",
                                 "26_a_b_20261326_140042.jpg", "26.jpg", "26_a_20260826.jpg"])
def test_parse_filename_rejects(bad):
    assert parse_filename(bad) is None


def test_parse_filename_underscore_in_location():
    p = parse_filename("7_loc_with_extra_parts_detail_20260825_061012.jpg")
    assert p.camera_id == 7 and p.captured_at.hour == 6


# ---------------------------------------------------------------- dim_camera
def test_split_location_code():
    assert split_location_code("TF-KS-01-วงเวียนใหญ่") == ("TF-KS-01", "วงเวียนใหญ่")
    assert split_location_code("BR-05-01-แยกสีลม-นราธิวาส") == ("BR-05-01", "แยกสีลม-นราธิวาส")
    assert split_location_code("TF2-JJ-S66-02-สะพานลอยซอยรัชดาภิเษก-30") == ("TF2-JJ-S66-02", "สะพานลอยซอยรัชดาภิเษก-30")
    assert split_location_code("แยกราชวัตร") == (None, "แยกราชวัตร")


def test_clean_en_placeholders():
    assert clean_en("connect BMAcctv") is None and clean_en("0") is None and clean_en(np.nan) is None
    assert clean_en(" Phra Athit Road ") == "Phra Athit Road"


def test_distance_and_sites():
    # 1 deg latitude ~ 110.6 km near Bangkok
    d = pairwise_dist_m(np.array([13.70]), np.array([100.50]), np.array([13.71]), np.array([100.50]))
    assert 1090 < d[0, 0] < 1120
    lat = np.array([13.7000, 13.7003, 13.7006, 13.8000])   # ~33 m steps chain together, last is far
    lon = np.array([100.5, 100.5, 100.5, 100.5])
    assert cluster_within(lat, lon, 50).tolist() == [1, 1, 1, 2]


def _geojson():
    def feat(code, tam, amp, poly):
        return {"type": "Feature", "geometry": mapping(poly),
                "properties": {"pro_code": "10", "tam_code": code, "tam_th": tam, "tam_en": tam + "_en",
                               "amp_th": amp, "amp_en": amp + "_en"}}
    return {"type": "FeatureCollection", "features": [
        feat("100101", "A", "ป้อมปราบศัตรูพ่า", box(100.4, 13.6, 100.5, 13.7)),
        feat("100102", "B", "X", box(100.5, 13.6, 100.6, 13.7)),
        {"type": "Feature", "geometry": mapping(box(0, 0, 1, 1)),
         "properties": {"pro_code": "11", "tam_code": "1", "tam_th": "o", "tam_en": "o", "amp_th": "o",
                        "amp_en": "o"}},
    ]}


def test_build_dim_camera():
    cctv = pd.DataFrame({
        "camera_id": [2, 1, 3], "location": ["TF-KS-01-วงเวียนใหญ่", "แยกราชวัตร", "แยกนอก"],
        "location_detail": ["a", "b", "c"], "location_en": ["connect BMAcctv", "Ratchawat", None],
        "location_detail_en": ["connect BMAcctv", "0", "x"], "latitude": [13.65, 13.6501, 13.65],
        "longitude": [100.45, 100.45, 100.65], "ip_address": ["10.0.0.1"] * 3, "image_count": [1, 2, 3],
    })
    df = build_dim_camera(cctv, _geojson())
    assert df.camera_id.tolist() == [1, 2, 3]
    assert "ip_address" not in df.columns
    r1, r2, r3 = (df.iloc[i] for i in range(3))
    assert r2.location == "วงเวียนใหญ่" and r2.location_code == "TF-KS-01" and pd.isna(r2.location_en)
    assert pd.isna(r1.location_detail_en)
    assert r1.site_id == r2.site_id != r3.site_id                      # ~11 m apart -> same site
    assert r1.khet_th == "ป้อมปราบศัตรูพ่าย" and r1.admin_match == "within"  # NAME_FIXES applied
    assert r3.admin_match == "nearest" and r3.admin_dist_m > 0 and r3.khwaeng_th == "B"


# ---------------------------------------------------------------- fact_image
def _jpg(path: Path, arr: np.ndarray):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr.astype(np.uint8)).save(path, quality=95)


def test_build_fact_image(tmp_path):
    rng = np.random.default_rng(0)
    scene = rng.integers(0, 255, (240, 320, 3))
    other = rng.integers(0, 255, (240, 320, 3))
    d = tmp_path / "1"
    _jpg(d / "1_a_b_20260825_060000.jpg", scene)
    _jpg(d / "1_a_b_20260825_061000.jpg", scene)                       # same frame -> duplicate
    _jpg(d / "1_a_b_20260825_062000.jpg", other)
    _jpg(d / "1_a_b_20260825_063000.jpg", np.full((240, 320, 3), 128))  # blank
    _jpg(d / "1_a_b_20260825_064000.jpg", other[:50, :50])              # too small
    (d / "1_a_b_20260825_065000.jpg").write_bytes(b"not a jpeg")       # corrupt
    _jpg(tmp_path / "9" / "9_a_b_20260825_200000.jpg", other)           # unknown camera
    _jpg(d / "garbage.jpg", other)                                      # unparseable
    (d / ".DS_Store").write_bytes(b"")

    df = build_fact_image(list_images(tmp_path), tmp_path, {1})
    reasons = dict(zip(df.file_name, df.reject_reason))
    assert reasons["1_a_b_20260825_060000.jpg"] is pd.NA
    assert reasons["1_a_b_20260825_061000.jpg"] == "duplicate"
    assert reasons["1_a_b_20260825_062000.jpg"] is pd.NA
    assert reasons["1_a_b_20260825_063000.jpg"] == "blank"
    assert reasons["1_a_b_20260825_064000.jpg"] == "too_small"
    assert reasons["1_a_b_20260825_065000.jpg"] == "corrupt"
    assert reasons["9_a_b_20260825_200000.jpg"] == "unknown_camera"
    assert reasons["garbage.jpg"] == "unparseable_name"
    assert len(df) == 8 and df.is_valid.sum() == 2

    ok = df.set_index("file_name")
    assert str(df.captured_at.dt.tz) == config.TZ
    assert ok.loc["1_a_b_20260825_061000.jpg", "gap_min"] == 10
    assert ok.loc["1_a_b_20260825_060000.jpg", "image_id"] == "1_20260825060000"
    assert ok.loc["1_a_b_20260825_060000.jpg", "capture_hour"] == pd.Timestamp("2026-08-25 06:00", tz=config.TZ)
    assert not ok.loc["1_a_b_20260825_060000.jpg", "is_night_clock"]
    assert ok.loc["9_a_b_20260825_200000.jpg", "is_night_clock"]
    assert ok.loc["1_a_b_20260825_060000.jpg", "path"] == "1/1_a_b_20260825_060000.jpg"


# ---------------------------------------------------------------- bronze helpers
def test_write_once_and_latest_partition(tmp_path):
    p = tmp_path / "fetched=2026-08-01" / "x.json"
    assert write_once(p, "a") and not write_once(p, "b")
    assert p.read_text() == "a"
    (tmp_path / "fetched=2026-09-01").mkdir()
    (tmp_path / "fetched=junk").mkdir()
    assert latest_partition(tmp_path, "fetched").name == "fetched=2026-09-01"


# ---------------------------------------------------------------- weather
def test_build_weather_hourly(tmp_path):
    loc = {"latitude": 13.75, "longitude": 100.5,
           "hourly": {"time": ["2026-08-25T00:00", "2026-08-25T01:00"], "precipitation": [0.0, 1.2],
                      "temperature_2m": [28.1, 27.9], "wind_speed_10m": [5, 6], "wind_direction_10m": [180, 190]}}
    f = tmp_path / "dt=2026-08-25" / "sites.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"locations": [loc, loc]}))               # two sites, same grid cell
    df = build_weather_hourly([f])
    assert len(df) == 2 and str(df.time.dt.tz) == config.TZ
    assert df.precipitation_mm.tolist() == [0.0, 1.2]


# ---------------------------------------------------------------- holiday
def test_parse_holidays(tmp_path):
    payload = {"holidayCalendarLists": [
        {"holidayDescription": "วันแม่แห่งชาติ", "date": "วันพุธ 12", "month": "สิงหาคม", "year": "2569"},
        {"holidayDescription": "วันปิยมหาราช", "date": "วันศุกร์ 23", "month": "ตุลาคม", "year": "2569"},
        {"holidayDescription": "broken", "date": "?", "month": "สิงหาคม", "year": "2569"},
    ]}
    f = tmp_path / "holiday_2569.json"
    f.write_text(json.dumps({"payload": payload}, ensure_ascii=False), encoding="utf-8")
    df = build_holiday([f, f])
    assert df.date.tolist() == [date(2026, 8, 12), date(2026, 10, 23)]
    assert df.name_th.tolist() == ["วันแม่แห่งชาติ", "วันปิยมหาราช"]


# ---------------------------------------------------------------- incident
@pytest.mark.parametrize("title,cat", [
    ("อุบัติเหตุ ถนนพระราม 4", "accident"), ("รถเสีย สะพานพระราม 8", "breakdown"),
    ("น้ำท่วม ซอยสุขุมวิท 50", "flood"), ("ฝนตก บางนา", "rain_report"), ("รถติด ลาดพร้าว", "jam"),
    ("ก่อสร้าง ถนนรามอินทรา", "construction"), ("เบี่ยงจราจร ถนนวิภาวดี", "diversion"),
    ("ปิดการจราจร ถนนราชดำเนิน", "closure"), ("เหตุเพลิงไหม้กองขยะ ซอย 20", "fire"), ("ประกาศ ทั่วไป", "other"), ("คืบหน้า อุบัติเหตุ", None),
])
def test_classify(title, cat):
    assert classify(title) == cat


def test_build_incident():
    payload = {"item": [
        {"eid": "1", "title": "อุบัติเหตุ A", "start_time": "2026-08-25 10:00:00", "stop_time": "2026-08-25 11:00:00",
         "latitude": "13.65", "longitude": "100.45", "severity": "2"},
        {"eid": "1", "title": "อุบัติเหตุ A", "start_time": "2026-08-25 10:00:00", "stop_time": "",
         "latitude": "13.65", "longitude": "100.45", "severity": "2"},                 # dup eid
        {"eid": "2", "title": "รถเสีย B", "start_time": "2022-01-01 10:00:00", "latitude": "13.65",
         "longitude": "100.45"},                                                       # old sticky item
        {"eid": "3", "title": "รถเสีย C", "start_time": "2026-08-25 12:00:00", "latitude": "15.0",
         "longitude": "100.45"},                                                       # outside Bangkok
        {"eid": "4", "title": "คืบหน้า D", "start_time": "2026-08-25 12:00:00", "latitude": "13.65",
         "longitude": "100.45"},                                                       # follow-up
    ], "pager": "<div/>"}
    df = build_incident(iter_items(payload), box(100.4, 13.6, 100.6, 13.7), date(2026, 8, 24), date(2026, 9, 1))
    assert df.eid.tolist() == [1]
    assert df.category.iloc[0] == "accident" and str(df.start_time.dt.tz) == config.TZ


def test_incident_create_time_comes_from_createtime():
    item = {"eid": "1", "title": "อุบัติเหตุ A", "start_time": "2026-08-25 10:00:00", "latitude": "13.65",
            "longitude": "100.45", "createtime": "2026-08-25 10:02:03"}
    blank = {**item, "eid": "2", "createtime": ""}
    df = build_incident([item, blank], box(100.4, 13.6, 100.6, 13.7), date(2026, 8, 24), date(2026, 9, 1))
    t = df.set_index("eid").create_time
    assert t[1] == pd.Timestamp("2026-08-25 10:02:03", tz=config.TZ) and pd.isna(t[2])
    assert list(df.columns) == ["eid", "title", "title_en", "category", "severity", "lat", "lon", "start_time",
                                "stop_time", "create_time", "source"]


class _LongdoPages(LongdoClient):
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def page(self, n):
        self.asked.append(n)
        return {"item": [{"eid": f"{n}-{i}", "start_time": t} for i, t in enumerate(self.pages.get(n, []))]}

    def first_page(self, until, lo=1, hi=8000):
        return 1


def _longdo_scrape(tmp_path, pages):
    client = _LongdoPages(pages)
    paths = longdo_scrape(date(2026, 8, 24), date(2026, 9, 1), fetched=date(2026, 12, 2), root=tmp_path, client=client)
    return [p.name for p in paths], client.asked


def test_longdo_old_item_inside_window_does_not_stop_early(tmp_path):
    pages = {1: ["2026-09-01 10:00:00", "2025-01-17 00:00:00"],      # old pinned item among current ones
             2: ["2026-08-28 10:00:00"],
             3: ["2026-08-24 01:00:00", "2026-08-23 23:00:00"],      # straddles the start of the window
             4: ["2026-08-23 20:00:00"], 5: ["2026-08-22 20:00:00"]}
    names, asked = _longdo_scrape(tmp_path, pages)
    assert names == ["page_0001.json", "page_0002.json", "page_0003.json", "page_0004.json"]
    assert asked == [1, 2, 3, 4]                                      # stops at the first page wholly before it


def test_longdo_stops_after_last_page(tmp_path):
    names, _ = _longdo_scrape(tmp_path, {1: ["2026-09-01 10:00:00"], 2: ["2026-08-28 10:00:00"]})
    assert names[-1] == "page_0003.json"                              # empty page = end of the list


# ---------------------------------------------------------------- course dataset (Google Drive)


def test_parse_folder_listing():
    html = ('<div class="flip-entry" id="entry-ABC_1"><a><div class="flip-entry-title">cctv_images.zip</div></a></div>'
            '<div class="flip-entry" id="entry-x-2"><a><div class="flip-entry-title">cctv_info.csv</div></a></div>')
    assert parse_folder_listing(html) == [DriveFile("ABC_1", "cctv_images.zip"), DriveFile("x-2", "cctv_info.csv")]


def test_member_target(tmp_path):
    nfd = unicodedata.normalize("NFD", "1_แยก_ก_20260825_060000.jpg")
    assert member_target(f"cctv_images/1/{nfd}", tmp_path) == tmp_path / "1" / unicodedata.normalize("NFC", nfd)
    assert member_target("1/a.jpg", tmp_path) == tmp_path / "1" / "a.jpg"
    for junk in ["cctv_images/", "cctv_images/1/", "__MACOSX/cctv_images/1/._a.jpg", "cctv_images/1/.DS_Store",
                 "cctv_images/1/notes.txt", "cctv_images/../evil.jpg", "cctv_images/a.jpg", "/abs/1/a.jpg"]:
        assert member_target(junk, tmp_path) is None, junk


def test_extract_images_resumable(tmp_path):
    z = tmp_path / "cctv_images.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("cctv_images/", "")
        zf.writestr("cctv_images/1/1_a_b_20260825_060000.jpg", b"x" * 10)
        zf.writestr("cctv_images/2/2_a_b_20260825_060000.jpg", b"y" * 20)
        zf.writestr("__MACOSX/cctv_images/1/._1_a_b_20260825_060000.jpg", b"junk")
    out = tmp_path / "images"
    assert extract_images(z, out) == {"extracted": 2, "skipped": 0, "ignored": 2}
    assert (out / "2" / "2_a_b_20260825_060000.jpg").read_bytes() == b"y" * 20
    (out / "2" / "2_a_b_20260825_060000.jpg").write_bytes(b"partial")  # truncated -> re-extracted
    assert extract_images(z, out) == {"extracted": 1, "skipped": 1, "ignored": 2}
    assert not list(out.rglob("*.tmp"))


def test_install_reference_csv_write_once(tmp_path):
    src = tmp_path / "fetched=2026-11-17" / "cctv_info.csv"
    src.parent.mkdir()
    src.write_text("camera_id\n1\n")
    dest = tmp_path / "ref" / "cctv_info.csv"
    assert install_reference_csv(src, dest) is True
    assert install_reference_csv(src, dest) is False
    assert find_existing("cctv_info.csv", tmp_path) == src
    src.write_text("camera_id\n2\n")
    with pytest.raises(RuntimeError):
        install_reference_csv(src, dest)


# ---------------------------------------------------------------- PCD air quality
PCD_88 = {"station": {"serial": 88, "name_en": "1BKK1009", "name_th": "ริมถนนพระรามสี่ "}, "timeframe": "hourly",
          "params": ["co", "no2", "pm10", "pm25", "temp", "rh", "bp", "rain"],
          "rows": [{"t": "2026-08-25 00:00:00.000", "co": -9999, "no2": -9999, "pm10": -9999, "pm25": 13.8,
                    "temp": 29.7, "rh": 54, "bp": 758, "rain": 0},
                   {"t": "2026-08-25 01:00:00.000", "co": -9999.0, "no2": -1, "pm10": None, "pm25": -9999,
                    "temp": 29.3, "rh": 57, "bp": 758, "rain": 1.2}]}
PCD_EMPTY = {"station": {"serial": 25, "name_en": "1BKK1007", "name_th": "x"}, "params": [], "rows": []}


def _pcd_station(serial, code, lat, lng, province="กรุงเทพมหานคร"):
    return {"serial": serial, "name_en": code, "name_th": f"{code} ", "province": province, "lat": lat, "lng": lng}


PCD_LIST = {"data": [_pcd_station(88, "1BKK1009", 13.73, 100.54), _pcd_station(25, "1BKK1007", 13.775, 100.569),
                     _pcd_station(122, "1BKK1004", 16.445, 102.835),          # wrong coordinates upstream
                     _pcd_station(93, "1ACR1001", 15.87, 104.62, "อำนาจเจริญ")]}


def test_air_hourly_parse():
    from src.air import build_air_hourly
    df = build_air_hourly([PCD_88, PCD_EMPTY, PCD_88], date(2026, 8, 25), date(2026, 8, 25))
    assert len(df) == 2 and set(df.station_code) == {"1BKK1009"}                # dedup; empty station adds nothing
    assert str(df.time.dt.tz) == config.TZ
    assert df.time.iloc[0] == pd.Timestamp("2026-08-25 00:00+07:00")            # wall clock kept, start of hour
    assert df.pm25.iloc[0] == 13.8 and pd.isna(df.pm25.iloc[1])
    assert df[["co", "no2", "pm10", "o3", "so2"]].isna().all().all()            # sentinels, negatives, absent
    assert df.rain_mm.tolist() == [0.0, 1.2] and df.pressure_mmhg.iloc[0] == 758
    with pytest.raises(ValueError):
        build_air_hourly([PCD_EMPTY], date(2026, 8, 25), date(2026, 8, 25))
    later = {**PCD_88, "rows": [{"t": "2026-08-26 00:00:00.000", "pm25": 1}]}
    assert len(build_air_hourly([PCD_88, later], date(2026, 8, 25), date(2026, 8, 25))) == 2   # window is enforced


def test_air_station_and_camera_match():
    from scrapers.pcd_air import bangkok_stations
    from src.air import build_air_hourly, build_air_station, build_camera_air_station
    from src.geo import AdminIndex
    admin = AdminIndex([{"properties": {"amp_th": "ปทุมวัน"}, "geometry": mapping(box(100.4, 13.6, 100.7, 13.9))}])
    hourly = build_air_hourly([PCD_88, PCD_EMPTY], date(2026, 8, 25), date(2026, 8, 25))
    st = build_air_station(bangkok_stations(PCD_LIST), hourly, admin).set_index("station_code")
    assert list(st.index) == ["1BKK1004", "1BKK1007", "1BKK1009"]               # other provinces dropped
    assert st.loc["1BKK1004", ["lat", "lon", "khet_th"]].isna().all()            # outside Bangkok -> not located
    assert st.loc["1BKK1009", "n_hours_with_pm25"] == 1 and st.loc["1BKK1009", "n_hours_with_rain"] == 2
    assert st.loc["1BKK1007", "n_hours_with_pm25"] == 0 and st.loc["1BKK1009", "khet_th"] == "ปทุมวัน"
    cams = pd.DataFrame({"camera_id": [1, 2], "latitude": [13.731, 13.89], "longitude": [100.541, 100.54]})
    m = build_camera_air_station(cams, st.reset_index(), n_hours=2, max_m=5000).set_index("camera_id")
    assert m.loc[1, "nearest_air_station_code"] == "1BKK1009" and m.loc[1, "air_station_dist_m"] < 200
    assert pd.isna(m.loc[2, "nearest_air_station_code"]) and pd.isna(m.loc[2, "air_station_dist_m"])  # too far
    m = build_camera_air_station(cams, st.reset_index(), n_hours=4, max_m=5000).set_index("camera_id")
    assert pd.isna(m.loc[1, "nearest_air_station_code"])                         # 1 of 4 hours < 50%
    assert m.loc[1, "nearest_rain_station_code"] == "1BKK1009"                   # 2 of 4 hours


class FakePCD:
    def __init__(self, fail_at=None, status=429, body=b"{}"):
        self.urls, self.fail_at, self.status, self.body = [], fail_at, status, body

    def get(self, url, timeout):
        from types import SimpleNamespace
        self.urls.append(url)
        ok = json.dumps(PCD_LIST if "getMapData" in url else {**PCD_88, "rows": []}).encode()
        failed = len(self.urls) == self.fail_at
        return SimpleNamespace(status_code=self.status if failed else 200, content=self.body if failed else ok,
                               raise_for_status=lambda: None)


def test_pcd_scrape_once_stops_when_blocked_and_resumes(tmp_path):
    from scrapers import pcd_air
    args = (date(2026, 8, 24), date(2026, 9, 1), date(2026, 11, 30), tmp_path)
    blocked = FakePCD(fail_at=3)
    with pytest.raises(pcd_air.Blocked):
        pcd_air.scrape(*args, sess=blocked, delay=0)
    assert len(blocked.urls) == 3 and pcd_air.latest_complete(tmp_path) is None  # stopped, partition incomplete
    with pytest.raises(RuntimeError):                                            # cannot resume with another window
        pcd_air.scrape(date(2026, 8, 25), *args[1:], sess=FakePCD(), delay=0)
    with pytest.raises(pcd_air.Blocked):                                         # captcha page
        pcd_air.scrape(*args, sess=FakePCD(fail_at=1, status=200, body=b"<html>"), delay=0)
    rest = FakePCD()
    out = pcd_air.scrape(*args, sess=rest, delay=0)
    assert len(rest.urls) == 2 and pcd_air.latest_complete(tmp_path) == out      # only what was missing
    manifest = json.loads((out / "_manifest.json").read_text())
    assert len(manifest["files"]) == 4 and all(f["status"] == 200 for f in manifest["files"].values())
    again = FakePCD()
    pcd_air.scrape(*args, sess=again, delay=0)
    assert again.urls == []
    retry = pcd_air.make_session().get_adapter("https://x").max_retries
    assert retry.total == 3 and not retry.is_retry("GET", 429, has_retry_after=True)


# ---------------------------------------------------------------- BMA traffic survey
def _bma_csv(rows, lat="Lat.", lon="Lon."):
    from src.traffic import PERIODS, VEHICLE_TYPES
    head = ["No", "Date", "Crossroads", "Road", *[f"{v}_{p}" for p in PERIODS for v in VEHICLE_TYPES], "Total_Vol",
            lat, lon]
    return ("\ufeff" + "\r\n".join([",".join(head), *rows]) + "\r\n").encode("utf-8")


ZEROS = ", -   " * 16


def test_traffic_survey_parse():
    from src.traffic import build_traffic_survey, source_month
    jul = _bma_csv([f'1,2026-07-06,"บางบอน\n(6 ก.ค. 69)",เอกชัย," 7,147 ", 80 {ZEROS}," 7,227 ",13.6739,100.4256',
                    f'2,2026-07-06,บางเขน(2),ก,1,2{ZEROS},99,13.7,',                 # wrong total, lon missing
                    f'3,2026-07-06,บางเขน(2),ก,5,6{ZEROS},11,13.7,100.100817'])      # same leg again, bad lon
    apr = _bma_csv([f"1,4/10/2026,x  y,r ,1,0{ZEROS},1,13.7,100.5"], "Lat", "Long")
    df = build_traffic_survey([("2026-07", jul), ("2026-04", apr)])
    assert len(df) == 4 * 18 and not df.duplicated(["source_month", "row_no", "period", "vehicle_type"]).any()
    one = df[(df.source_month == "2026-07") & (df.row_no == 1)]
    assert one.crossroads.iloc[0] == "บางบอน" and one.note.iloc[0] == "6 ก.ค. 69"
    assert one["count"].sum() == 7227 and one.total_matches.all()
    assert one.set_index(["period", "vehicle_type"])["count"][("07-09", "car")] == 7147
    two = df[(df.source_month == "2026-07") & (df.row_no == 2)]
    assert two.crossroads.iloc[0] == "บางเขน(2)" and two.note.isna().all()           # part of the name
    assert not two.total_matches.any() and two[["lat", "lon"]].isna().all().all()
    assert df.loc[df.row_no == 3, "lat"].isna().all()
    a = df[df.source_month == "2026-04"].iloc[0]
    assert a.survey_date == date(2026, 4, 10) and (a.crossroads, a.road) == ("x y", "r")   # M/D/YYYY
    assert source_month("ปริมาณจราจรเดือนกรกฎาคม 2569") == "2026-07"
    for bad in ([("2026-06", jul)], [("2026-07", jul.replace(b"Car_7-9", b"Auto_7-9"))],
                [("2026-07", jul.replace(b" 80 ", b" x "))], []):
        with pytest.raises(ValueError):
            build_traffic_survey(bad)


def test_bma_scrape(tmp_path):
    from types import SimpleNamespace
    from scrapers import bma_traffic
    rid = "2d9e8b43-ff02-4564-aee7-0923a5a86016"
    res = {"id": rid, "name": "x", "format": "CSV", "url": f"https://data.bangkok.go.th/{rid}.csv"}
    pkg = {"result": {"resources": [res, {"id": "doc", "format": "PDF", "url": "https://elsewhere/x"}]}}
    urls = []

    def get(url, timeout):
        urls.append(url)
        body = json.dumps(pkg).encode() if "package_show" in url else b"a,b"
        return SimpleNamespace(content=body, raise_for_status=lambda: None)

    sess = SimpleNamespace(get=get)
    out = bma_traffic.scrape(date(2026, 12, 1), tmp_path, sess, delay=0)
    bma_traffic.scrape(date(2026, 12, 1), tmp_path, sess, delay=0)
    assert len(urls) == 2 and (out / f"{rid}.csv").read_bytes() == b"a,b"
    assert bma_traffic.latest_complete(tmp_path) == out
    for bad in ({**res, "id": "../../evil"}, {**res, "url": "https://evil.example/x.csv"}):
        with pytest.raises(ValueError):
            bma_traffic.csv_resources({"result": {"resources": [bad]}})


# ---------------------------------------------------------------- contracts / share
def _fact_image_sample() -> pd.DataFrame:
    ts = pd.date_range("2026-08-25 06:00", periods=4, freq="10min", tz=config.TZ)
    return pd.DataFrame({
        "image_id": [f"1_{t:%Y%m%d%H%M%S}" for t in ts], "camera_id": pd.array([1] * 4, "Int64"),
        "captured_at": ts, "capture_date": [t.date() for t in ts], "capture_hour": ts.floor("h"),
        "is_night_clock": pd.array([False] * 4, "boolean"), "gap_min": [np.nan, 10.0, 10.0, 10.0],
        "is_valid": [True, True, True, False], "reject_reason": [None, None, None, "duplicate"],
        "brightness": [100.0] * 4, "contrast": [30.0] * 4, "width": pd.array([320] * 4, "Int64"),
        "height": pd.array([240] * 4, "Int64"), "file_bytes": [1000] * 4, "dhash": ["0" * 16] * 4,
        "file_name": [f"1_a_b_{t:%Y%m%d_%H%M%S}.jpg" for t in ts],
        "path": [f"1/1_a_b_{t:%Y%m%d_%H%M%S}.jpg" for t in ts],
    })


def test_contract_enums_match_pipeline():
    from contracts import schemas
    from src.image_metadata import REJECT_REASONS
    from src.incident import CATEGORY_RULES
    assert schemas.REJECT_REASONS == REJECT_REASONS
    assert set(schemas.INCIDENT_CATEGORIES) == {c for _, c in CATEGORY_RULES} | {"other"}


def test_fact_image_contract_rejects_naive_and_inconsistent():
    from pandera.errors import SchemaErrors
    from contracts.schemas import validate
    good = _fact_image_sample()
    validate("fact_image", good)
    naive = good.assign(captured_at=good.captured_at.dt.tz_localize(None))
    bad_flag = good.assign(is_valid=[True] * 4)  # valid but has a reject_reason
    for bad in (naive, bad_flag):
        with pytest.raises(SchemaErrors):
            validate("fact_image", bad)


def test_fake_detection_contract_and_deterministic():
    from src.fake_detection import MODEL_VERSION, build_fake_detection
    img = _fact_image_sample()
    a, b = build_fake_detection(img), build_fake_detection(img)
    pd.testing.assert_frame_equal(a, b)
    assert set(a.image_id) == set(img.loc[img.is_valid, "image_id"])
    assert (a.model_version == MODEL_VERSION).all()
    assert a.loc[a[["n_car", "n_motorcycle", "n_bus", "n_truck"]].sum(axis=1) == 0, "mean_conf"].isna().all()


def test_publish_tables_validates_and_guards_detection(tmp_path, monkeypatch):
    from pandera.errors import SchemaErrors
    from src import share
    monkeypatch.setenv("SHARE_DIR", "")
    monkeypatch.delenv("SHARE_DRIVE_FOLDER_ID", raising=False)  # never touch the real Drive from tests
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    assert config.share_dir() == tmp_path / "d" / "share"   # empty SHARE_DIR = unset
    root = tmp_path / "share"
    paths = share.publish_tables({"fact_image": _fact_image_sample()}, "silver", root)
    assert paths["fact_image"].exists() and not list(root.rglob("*.tmp"))
    manifest = json.loads((root / "_manifest.json").read_text())
    assert manifest["tables"]["silver/fact_image"]["rows"] == 4
    with pytest.raises(SchemaErrors):
        share.publish_tables({"fact_image": _fact_image_sample().drop(columns="path")}, "silver", root)
    with pytest.raises(ValueError):
        share.publish_tables({}, "detection", root)
    assert share.read_detection(root) is None


# ---------------------------------------------------------------- Google Drive mirror (fake client)
class FakeDrive:
    """In-memory Drive: folders/files by id; `update` only works on existing files, like a service account."""

    def __init__(self):
        from src.gdrive import RemoteFile
        self.RF, self.nodes, self.parent, self.data, self.n = RemoteFile, {}, {}, {}, 0

    def add(self, parent: str, name: str, folder: bool = False, data: bytes = b"") -> str:
        self.n += 1
        fid = f"id{self.n}"
        self.nodes[fid], self.parent[fid] = (name, folder), parent
        if not folder:
            self.data[fid] = data
        return fid

    def _rf(self, fid):
        import hashlib
        name, folder = self.nodes[fid]
        return self.RF(fid, name, folder, None if folder else hashlib.md5(self.data[fid]).hexdigest())

    def children(self, folder_id):
        return [self._rf(f) for f, p in self.parent.items() if p == folder_id]

    def update(self, file_id, local):
        self.data[file_id] = local.read_bytes()
        return self._rf(file_id)

    def download(self, file_id, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.data[file_id])


def test_gdrive_sync_up_requires_placeholders(tmp_path):
    from src.gdrive import MissingPlaceholders, remote_status, resolve, sync_up
    fd = FakeDrive()
    silver = fd.add("root", "silver", folder=True)
    fd.add(silver, "a.parquet", data=b"old")
    (tmp_path / "silver").mkdir()
    (tmp_path / "silver" / "a.parquet").write_bytes(b"new")
    (tmp_path / "silver" / "b.parquet").write_bytes(b"bbb")

    with pytest.raises(MissingPlaceholders) as e:      # b has no placeholder -> nothing uploaded
        sync_up(tmp_path, ["silver/a.parquet", "silver/b.parquet"], fd, "root")
    assert e.value.paths == ["silver/b.parquet"]
    assert fd.data[resolve(fd, "root", "silver/a.parquet").id] == b"old"

    assert remote_status(tmp_path, ["silver/a.parquet", "silver/b.parquet"], fd, "root") == {
        "silver/a.parquet": "stale", "silver/b.parquet": "missing"}
    fd.add(silver, "b.parquet")
    sync_up(tmp_path, ["silver/a.parquet", "silver/b.parquet"], fd, "root")
    assert set(remote_status(tmp_path, ["silver/a.parquet", "silver/b.parquet"], fd, "root").values()) == {"ok"}


def test_gdrive_fetch(tmp_path):
    from src.gdrive import fetch
    fd = FakeDrive()
    det = fd.add("root", "detection", folder=True)
    assert fetch("detection/x.parquet", tmp_path / "x.parquet", fd, "root") is False
    fd.add(det, "x.parquet", data=b"payload")
    assert fetch("detection/x.parquet", tmp_path / "x.parquet", fd, "root") is True
    assert (tmp_path / "x.parquet").read_bytes() == b"payload"


def test_gdrive_disabled_without_config(monkeypatch, tmp_path):
    from src import gdrive
    monkeypatch.setenv("GDRIVE_SA_KEY", str(tmp_path / "nope.json"))
    monkeypatch.setenv("SHARE_DRIVE_FOLDER_ID", "abc")
    assert not gdrive.enabled()                     # key file missing
    monkeypatch.setenv("SHARE_DRIVE_FOLDER_ID", "")
    (tmp_path / "nope.json").write_text("{}")
    assert not gdrive.enabled()                     # folder id empty


# ---------------------------------------------------------------- gold
def _gold_inputs():
    from datetime import date as d
    dim = pd.DataFrame({"camera_id": [1, 2], "latitude": [13.7500, 13.8000], "longitude": [100.5000, 100.6000],
                        "site_id": [1, 2], "khet_th": ["ก", "ข"], "khet_en": ["A", "B"]})
    ts = pd.to_datetime(["2026-08-29 08:00", "2026-08-29 08:10", "2026-08-29 09:00", "2026-08-29 08:00",
                         "2026-08-29 08:20"]).tz_localize(config.TZ)
    fi = pd.DataFrame({"image_id": [f"{c}_{t:%Y%m%d%H%M%S}" for c, t in zip([1, 1, 1, 2, 2], ts)],
                       "camera_id": pd.array([1, 1, 1, 2, 2], "Int64"), "capture_hour": ts.floor("h"),
                       "is_valid": [True, True, True, True, False]})
    det = pd.DataFrame({"image_id": fi.image_id[:4], "n_car": [2, 4, 1, 10], "n_motorcycle": [0, 0, 1, 0],
                        "n_bus": [0, 0, 0, 0], "n_truck": [0, 0, 0, 0], "mean_conf": [.5] * 4,
                        "model_version": ["m1"] * 4})
    times = pd.date_range("2026-08-29 00:00", periods=48, freq="h", tz=config.TZ)
    weather = pd.DataFrame({"grid_lat": 13.75, "grid_lon": 100.5, "time": times,
                            "precipitation_mm": [float(t.hour) for t in times], "temperature_c": 30.0})
    inc = pd.DataFrame({"eid": [7, 8], "lat": [13.7501, 13.9], "lon": [100.5001, 100.9],
                        "category": ["accident", "flood"],
                        "start_time": pd.to_datetime(["2026-08-29 08:30", "2026-08-29 08:30"]).tz_localize(config.TZ),
                        "stop_time": pd.to_datetime(["2026-08-29 09:30", "2026-08-29 09:30"]).tz_localize(config.TZ)})
    hol = pd.DataFrame({"date": [d(2026, 8, 29)], "name_th": ["x"]})
    air_h = pd.DataFrame({"station_code": "S1", "time": times, "pm25": [float(t.hour) for t in times],
                          "rain_mm": 0.5})
    cam_air = pd.DataFrame({"camera_id": [1, 2], "nearest_air_station_code": ["S1", None],
                            "nearest_rain_station_code": [None, "S1"]})
    return dim, fi, det, weather, inc, hol, air_h, cam_air


def _survey(rows):
    """rows = (date, crossroads, road, lat, lon, {(period, type): count}); unlisted counts are 0."""
    from src.traffic import PERIODS, VEHICLE_TYPES
    return pd.DataFrame([{"survey_date": dt, "crossroads": x, "road": r, "lat": la, "lon": lo, "period": p,
                          "vehicle_type": v, "count": c.get((p, v), 0)}
                         for dt, x, r, la, lo, c in rows for p in PERIODS.values()
                         for v in VEHICLE_TYPES.values()])


def test_gold_camera_hourly():
    from src.gold import build_camera_hourly
    dim, fi, det, w, inc, hol, ah, ca = _gold_inputs()
    h = build_camera_hourly(dim, fi, det, w, inc, hol, ah, ca).set_index(["camera_id", "capture_hour"])
    at = lambda c, hh: h.loc[(c, pd.Timestamp(f"2026-08-29 {hh}:00", tz=config.TZ))]  # noqa: E731
    assert h.n_images_valid.sum() == 4                          # invalid image not counted
    assert at(1, "08").n_images_valid == 2 and at(1, "08").avg_car == 3.0
    assert at(1, "09").avg_total_vehicles == 2.0
    assert at(1, "08").sum_car == 6 and at(1, "08").sum_total_vehicles == round(at(1, "08").avg_total_vehicles * 2)
    assert str(h.sum_total_vehicles.dtype) == "Int64"
    assert at(1, "08").precipitation_mm == 9.0                   # bucket 08 takes label 09 (rain over 08-09)
    assert at(1, "08").has_incident_500m and at(1, "08").incident_categories == "accident"
    assert at(1, "09").has_incident_500m                         # 08:30-09:30 overlaps 09:00
    assert not at(2, "08").has_incident_500m                     # flood is far away
    assert at(1, "08").is_holiday and at(1, "08").is_weekend and not at(1, "08").is_night
    assert at(1, "08").pm25 == 8.0 and at(1, "09").pm25 == 9.0   # PCD hour = start of hour: no shift
    assert pd.isna(at(2, "08").pm25)                             # camera without a station
    assert pd.isna(at(1, "08").rain_station_mm) and at(2, "08").rain_station_mm == 0.5  # matched separately
    assert h.aqi.isna().all()


def test_gold_build_all_contract_and_conservation():
    from src.gold import build_all
    dim, fi, det, w, inc, hol, ah, ca = _gold_inputs()
    dim = dim.assign(location="x", location_detail="x", location_en=None, location_detail_en=None,
                     location_code=None, image_count=1, khwaeng_th="x", khwaeng_en="x", khwaeng_code="1",
                     admin_match="within", admin_dist_m=0.0)
    survey = _survey([(date(2026, 7, 1), "far", "r", 13.9, 100.9, {("07-09", "car"): 5})])
    m = build_all(dim, fi, det, w, inc, hol, ah, ca, survey)                     # validates every mart
    d = m["mart_district_daily"].set_index("khet_th")
    assert d.n_images_valid.sum() == 4
    assert d.loc["ก", "avg_total_vehicles"] == pytest.approx(8 / 3)  # (2 + 4 + 2) / 3 images
    assert d.loc["ก", "peak_hour"] == 8 and d.loc["ก", "n_incidents"] == 1 and d.loc["ข", "n_incidents"] == 0
    assert d.loc["ก", "precipitation_mm"] == pytest.approx(sum(range(1, 24)))  # labels 01..23 of the 29th
    assert d.loc["ก", "pm25"] == pytest.approx(11.5) and pd.isna(d.loc["ข", "pm25"])  # mean of all 24 hours
    assert m["mart_traffic_validation"].empty                    # no junction near a camera
    i = m["mart_incident"]
    assert set(i.eid) == {7} and sorted(i.rel_hour) == list(range(-3, 4))
    assert i.set_index("rel_hour").loc[0, "n_images_valid"] == 2


def test_traffic_validation():
    from contracts.schemas import validate
    from src.gold import build_traffic_validation
    dim = pd.DataFrame({"camera_id": [1, 2, 3], "site_id": [1, 1, 2], "latitude": [13.75, 13.7501, 13.80],
                        "longitude": [100.50, 100.50, 100.60]})
    hours = pd.date_range("2026-08-26 06:00", periods=14, freq="h", tz=config.TZ)     # Wednesday, 06-19
    ch = pd.DataFrame({"site_id": 1, "capture_hour": hours, "avg_car": [99.] + [8.] * 2 + [4.] * 8 + [8.] * 2 + [99.],
                       "avg_bus": 0.0, "avg_truck": 0.0, "is_weekend": False, "is_holiday": False})
    weekend = ch.assign(avg_car=1000.0, is_weekend=True)                              # ignored
    holiday_row = ch.assign(avg_car=1000.0, is_holiday=True)                          # ignored
    gap = ch[ch.capture_hour.dt.hour != 8].assign(site_id=2)                          # one hour missing
    ch = pd.concat([ch, weekend, holiday_row, gap], ignore_index=True)
    counts = {("07-09", "car"): 100, ("07-09", "van"): 60, ("09-17", "car"): 320, ("17-19", "truck"): 100,
              ("17-19", "minibus"): 60, ("07-09", "three_wheeler"): 9999}
    sv = _survey([(date(2026, 7, 1), "A", "r1", 13.7501, 100.5001, counts),
                  (date(2026, 7, 4), "A", "r1", 13.7501, 100.5001, {("07-09", "truck"): 10**6}),   # Saturday
                  (date(2026, 5, 1), "A", "r1", 13.7501, 100.5001, {("07-09", "truck"): 10**6}),   # holiday
                  (date(2026, 7, 1), "B", "r2", 13.8001, 100.6001, counts),
                  (date(2026, 7, 1), "far", "r3", 13.90, 100.90, counts),
                  (date(2026, 7, 1), "nocoord", "r4", np.nan, np.nan, counts)])
    hol = pd.DataFrame({"date": [date(2026, 5, 1)]})
    t = validate("mart_traffic_validation", build_traffic_validation(ch, dim, sv, hol, 200.0))
    assert set(t.crossroads) == {"A", "B"}
    a = t[t.crossroads == "A"].set_index(["metric", "category"])
    assert (a.site_id == 1).all() and (a.n_cameras == 2).all() and a.match_dist_m.max() < 20
    assert a.survey_share["vehicle_type"].to_dict() == pytest.approx({"car": .75, "bus": 60 / 640, "truck": 100 / 640})
    # per hour: 160/2=80, 320/8=40, 160/2=80 -> 0.4/0.2/0.4; model per hour 8/4/8 -> same shares
    expect = {"07-09": .4, "09-17": .2, "17-19": .4}
    assert a.survey_share["period"].to_dict() == pytest.approx(expect)
    assert a.model_share["period"].to_dict() == pytest.approx(expect)
    assert a.abs_diff["period"].max() == pytest.approx(0) and a.abs_diff[("vehicle_type", "car")] == pytest.approx(.25)
    b = t[t.crossroads == "B"]
    assert len(b) == 6 and b.model_share.isna().all() and b.survey_share.notna().all()  # no partial model mean


def test_pick_detection():
    from src.gold import pick_detection
    fake = pd.DataFrame({"image_id": ["a"], "model_version": ["fake-0.1"]})
    real = pd.DataFrame({"image_id": ["a", "a"], "model_version": ["v1", "v2"]})
    assert pick_detection(None, fake) is fake
    assert pick_detection(real.iloc[:0], fake) is fake
    with pytest.raises(ValueError):
        pick_detection(real, fake)                              # two versions, none chosen
    assert list(pick_detection(real, fake, "v2").model_version) == ["v2"]


def test_published_paths_layers():
    from src.share import published_paths
    assert published_paths()[0] == "_manifest.json"
    assert "gold/mart_incident.parquet" in published_paths() and "silver/fact_image.parquet" in published_paths()
    silver = published_paths("silver", manifest=False)
    assert "_manifest.json" not in silver and "contracts/schemas.py" in silver
    assert not any(p.startswith("gold/") for p in silver)
    assert published_paths("gold", manifest=False) == [f"gold/{t}.parquet" for t in
                                                       ["dim_camera", "mart_camera_hourly", "mart_district_daily",
                                                        "mart_incident", "mart_traffic_validation"]]


# ---------------------------------------------------------------- detection delivery gate
def _delivery(ids, **kw):
    return pd.DataFrame({"image_id": list(ids), "n_car": 3, "n_motorcycle": 1, "n_bus": 1, "n_truck": 1,
                         "mean_conf": 0.6, "model_version": "m1", **kw})


def _many_images(n=1000, n_invalid=10):
    ts = pd.date_range("2026-08-25 06:00", periods=n + n_invalid, freq="1min", tz=config.TZ)
    return pd.DataFrame({"image_id": [f"26_{t:%Y%m%d%H%M%S}" for t in ts], "camera_id": pd.array([26] * len(ts), "Int64"),
                         "capture_date": [t.date() for t in ts], "is_valid": [True] * n + [False] * n_invalid,
                         "file_name": [f"26_แยกกำ_{t:%Y%m%d_%H%M%S}.jpg" for t in ts]})


def test_detection_gate_accepts_ids_file_names_and_raw_set():
    from src.detection import build_fact_detection
    img = _many_images()
    det, rep = build_fact_detection(_delivery(img.image_id), img)             # run on all raw images
    assert rep.metrics["missing_valid"] == 0 and rep.metrics["rows_of_rejected_images"] == 10 and not rep.warnings
    for form in ("NFC", "NFD"):
        names = img.file_name.map(lambda s: unicodedata.normalize(form, s))
        det2, rep2 = build_fact_detection(_delivery(names), img)
        assert rep2.metrics["converted_ids"] == len(img)
        pd.testing.assert_frame_equal(det, det2)


def test_detection_gate_threshold():
    from src.detection import DeliveryRejected, build_fact_detection
    img = _many_images()
    ok = img[img.is_valid].image_id
    _, rep = build_fact_detection(_delivery(ok.iloc[5:]), img, 0.5)           # 5 of 1000 = exactly the limit
    assert rep.metrics["missing_valid"] == 5 and "5 of 1000" in rep.warnings[0]
    with pytest.raises(DeliveryRejected, match="6 of 1000"):
        build_fact_detection(_delivery(ok.iloc[6:]), img, 0.5)


@pytest.mark.parametrize("change,match", [
    (lambda d: d.assign(model_version="fake-9"), "fake"),
    (lambda d: pd.concat([d, _delivery(["99_20260825000000"])]), "not in fact_image"),
    (lambda d: d.assign(image_id=d.image_id + ".png"), "not in fact_image"),
    (lambda d: d.drop(columns="n_bus"), "contract"),
    (lambda d: pd.concat([d, d.head(1)]), "contract"),
    (lambda d: pd.concat([d, d.assign(model_version="m2")]), "GOLD_MODEL_VERSION"),
    (lambda d: d.assign(n_car=0, n_motorcycle=0, n_bus=0, n_truck=0, mean_conf=np.nan), "0 vehicles"),
    (lambda d: d.iloc[:0], "contract|no row"),
])
def test_detection_gate_rejects(change, match):
    from src.detection import DeliveryRejected, build_fact_detection
    img = _many_images(50, 5)
    with pytest.raises(DeliveryRejected, match=match):
        build_fact_detection(change(_delivery(img.image_id)), img)


def test_detection_gate_same_image_as_name_and_id_is_rejected():
    from src.detection import DeliveryRejected, build_fact_detection
    img = _many_images(50, 0)
    both = pd.concat([_delivery(img.image_id), _delivery(img.file_name.head(1))], ignore_index=True)
    with pytest.raises(DeliveryRejected, match="repeat an image_id"):
        build_fact_detection(both, img)


def test_detection_gate_warns_and_selects_version():
    from src.detection import build_fact_detection
    img = _many_images(50, 0)
    d = pd.concat([_delivery(img.image_id, n_bus=0), _delivery(img.image_id, model_version="m2")], ignore_index=True)
    det, rep = build_fact_detection(d, img, model_version="m1")
    assert set(det.model_version) == {"m1"} and any("n_bus" in w for w in rep.warnings)


def test_detection_run_never_replaces_good_silver(tmp_path, monkeypatch):
    from src import detection, share
    for k, v in {"DATA_DIR": str(tmp_path), "SHARE_DIR": "", "SHARE_DRIVE_FOLDER_ID": "", "GOLD_MODEL_VERSION": "",
                 "REQUIRE_REAL_DETECTION": "", "DETECTION_MAX_MISSING_PCT": ""}.items():
        monkeypatch.setenv(k, v)
    img = _many_images(50, 5)
    silver, src = config.silver_path("fact_detection"), share.detection_path()
    silver.parent.mkdir(parents=True)
    src.parent.mkdir(parents=True)
    img.to_parquet(config.silver_path("fact_image"))
    assert detection.run() is None and detection.read_silver() is None          # nothing delivered: fake allowed
    monkeypatch.setenv("REQUIRE_REAL_DETECTION", "1")
    with pytest.raises(detection.NotDelivered):
        detection.run()
    monkeypatch.setenv("REQUIRE_REAL_DETECTION", "")

    _delivery(img.file_name).to_parquet(src)
    assert detection.run().metrics["converted_ids"] == 55
    detection.run()
    assert len(list(detection.bronze_root().rglob("*.parquet"))) == 1            # same content kept once
    good = silver.read_bytes()
    _delivery(img.image_id.head(10)).to_parquet(src)                             # bad second delivery
    with pytest.raises(detection.DeliveryRejected):
        detection.run()
    assert silver.read_bytes() == good and len(list(detection.bronze_root().rglob("*.parquet"))) == 2
    src.unlink()
    with pytest.raises(detection.NotDelivered):                                  # no silent return to fake data
        detection.run()


def test_gold_sums_match_averages_check():
    from defs.checks import _sums_match_avgs
    h = pd.DataFrame({"n_images_valid": [6, 6, 6, 0], "avg_total_vehicles": [19.5, 0.0, 10.0, None],
                      "sum_total_vehicles": pd.array([117, 0, 50, None], dtype="Int64")})   # 50 = 5 images counted
    assert _sums_match_avgs(h)
    assert not _sums_match_avgs(h.assign(sum_total_vehicles=pd.array([118, 0, 50, None], dtype="Int64")))
    assert not _sums_match_avgs(h.assign(sum_total_vehicles=pd.array([117, 0, 70, None], dtype="Int64")))  # 7 > 6
    assert not _sums_match_avgs(h.assign(sum_total_vehicles=pd.array([117, 0, 50, 0], dtype="Int64")))     # null lost
