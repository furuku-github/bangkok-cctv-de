"""Gold marts from Silver only (contracts/gold.md). Pure functions; `run()` reads/writes parquet.

    python -m src.gold

Inputs: dim_camera, fact_image, fact_detection (silver, written by src/detection.py; else fact_detection_fake),
weather_hourly, incident, holiday, air_hourly, camera_air_station, traffic_survey.  Join keys: camera_id + capture_hour (hour buckets, Asia/Bangkok).

Rules
- Vehicle averages are per valid image: avg_x = mean(n_x) over valid images with a detection row.
- Weather: each camera takes its nearest Open-Meteo grid cell (UTM metres). Open-Meteo labels hour T with
  precipitation over (T-1h, T], so bucket [H, H+1) takes precipitation labelled H+1; temperature is the
  instantaneous value at H.
- Incident near camera: distance <= 500 m AND [start_time, stop_time] overlaps [H, H+1).
- pm25 / rain_station_mm: PCD station nearest to the camera, same hour (PCD time = start of hour, so no shift).
- aqi: PCD history has no AQI -> null.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

from contracts.schemas import INCIDENT_RADIUS_M, INCIDENT_WINDOW_H, SCHEMAS, TRAFFIC_CATEGORIES, validate
from src import config
from src.geo import pairwise_dist_m
from src.io import write_parquet

VEHICLES = ["car", "motorcycle", "bus", "truck"]
NIGHT_START_H, NIGHT_END_H = 19, 6
MARTS = ["dim_camera", "mart_camera_hourly", "mart_district_daily", "mart_incident",
         "mart_traffic_validation"]


# ---------------------------------------------------------------- detection choice
def pick_detection(real: pd.DataFrame | None, fake: pd.DataFrame, model_version: str | None = None
                   ) -> pd.DataFrame:
    """Real detections when delivered (one model_version), else the fake ones."""
    if real is None or real.empty:
        return fake
    versions = sorted(real.model_version.unique())
    if model_version is None:
        if len(versions) > 1:
            raise ValueError(f"fact_detection has {versions}; set GOLD_MODEL_VERSION to choose one")
        model_version = versions[0]
    if model_version not in versions:
        raise ValueError(f"GOLD_MODEL_VERSION={model_version!r} not in {versions}")
    return real[real.model_version == model_version]


# ---------------------------------------------------------------- spatial joins
def nearest_grid(dim_camera: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """camera_id -> (grid_lat, grid_lon) of the closest weather grid cell."""
    grid = weather[["grid_lat", "grid_lon"]].drop_duplicates().reset_index(drop=True)
    d = pairwise_dist_m(dim_camera.latitude, dim_camera.longitude, grid.grid_lat, grid.grid_lon)
    g = grid.iloc[d.argmin(axis=1)].reset_index(drop=True)
    return pd.DataFrame({"camera_id": dim_camera.camera_id.to_numpy(), "grid_lat": g.grid_lat.to_numpy(),
                         "grid_lon": g.grid_lon.to_numpy()})


def grid_source_id(lat: float, lon: float) -> str:
    return f"open-meteo:{lat:.4f},{lon:.4f}"


def env_sources(dim_camera: pd.DataFrame, weather: pd.DataFrame, camera_station: pd.DataFrame) -> pd.DataFrame:
    """camera_id -> the sources mart_camera_hourly uses: pm25_source_id (PCD station, null when none in range)
    and temp_source_id (Open-Meteo grid cell). Same joins as build_camera_hourly, so cameras with one id share
    one series."""
    grid = nearest_grid(dim_camera, weather)
    pm = dim_camera[["camera_id"]].merge(camera_station[["camera_id", "nearest_air_station_code"]],
                                         on="camera_id", how="left")
    return pd.DataFrame({
        "camera_id": grid.camera_id.to_numpy(),
        "pm25_source_id": pm.nearest_air_station_code.astype(object).where(pm.nearest_air_station_code.notna(),
                                                                           None).to_numpy(),
        "temp_source_id": [grid_source_id(a, b) for a, b in zip(grid.grid_lat, grid.grid_lon)]})


def camera_incident_pairs(dim_camera: pd.DataFrame, incident: pd.DataFrame,
                          radius_m: float = INCIDENT_RADIUS_M) -> pd.DataFrame:
    """Every (camera, incident) within radius_m, with distance_m."""
    cols = ["camera_id", "eid", "distance_m", "category", "start_time", "stop_time"]
    if incident.empty:
        return pd.DataFrame(columns=cols)
    d = pairwise_dist_m(dim_camera.latitude, dim_camera.longitude, incident.lat, incident.lon)
    ci, ii = np.nonzero(d <= radius_m)
    pairs = incident.iloc[ii][["eid", "category", "start_time", "stop_time"]].reset_index(drop=True)
    pairs.insert(0, "camera_id", dim_camera.camera_id.to_numpy()[ci])
    pairs.insert(2, "distance_m", d[ci, ii])
    return pairs[cols]


# ---------------------------------------------------------------- mart_camera_hourly
def camera_hour_counts(fact_image: pd.DataFrame, detection: pd.DataFrame) -> pd.DataFrame:
    """One row per camera x hour that has any parseable image."""
    img = fact_image[fact_image.camera_id.notna() & fact_image.capture_hour.notna()].copy()
    img["camera_id"] = img.camera_id.astype("int64")
    det = detection[["image_id", *[f"n_{v}" for v in VEHICLES]]]
    valid = img[img.is_valid].merge(det, on="image_id", how="left")
    valid["n_total"] = valid[[f"n_{v}" for v in VEHICLES]].sum(axis=1, min_count=4)
    agg = valid.groupby(["camera_id", "capture_hour"]).agg(
        n_images_valid=("image_id", "size"),
        **{f"avg_{v}": (f"n_{v}", "mean") for v in VEHICLES}, avg_total_vehicles=("n_total", "mean"),
        **{f"sum_{v}": (f"n_{v}", lambda s: s.sum(min_count=1)) for v in VEHICLES},
        sum_total_vehicles=("n_total", lambda s: s.sum(min_count=1)))
    hours = img[["camera_id", "capture_hour"]].drop_duplicates()
    out = hours.merge(agg.reset_index(), on=["camera_id", "capture_hour"], how="left")
    out["n_images_valid"] = out.n_images_valid.fillna(0).astype("int64")
    # Sums count only images that have detections; null when none has (same rows where avg_* is null).
    for c in [*(f"sum_{v}" for v in VEHICLES), "sum_total_vehicles"]:
        out[c] = out[c].astype("Int64")
    return out


def incident_flags(hours: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    """has_incident_500m + sorted categories for each camera x hour."""
    out = hours[["camera_id", "capture_hour"]].copy()
    if pairs.empty:
        out["has_incident_500m"], out["incident_categories"] = False, None
        return out
    m = out.merge(pairs[["camera_id", "category", "start_time", "stop_time"]], on="camera_id")
    hit = m[(m.start_time < m.capture_hour + pd.Timedelta(hours=1)) & (m.stop_time >= m.capture_hour)]
    cats = (hit.groupby(["camera_id", "capture_hour"]).category
            .agg(lambda s: ",".join(sorted(set(s)))).rename("incident_categories").reset_index())
    out = out.merge(cats, on=["camera_id", "capture_hour"], how="left")
    out["has_incident_500m"] = out.incident_categories.notna()
    out["incident_categories"] = out.incident_categories.astype(object).where(out.incident_categories.notna(), None)
    return out


def station_values(hours: pd.DataFrame, air_hourly: pd.DataFrame, camera_station: pd.DataFrame,
                   code_col: str, value: str) -> np.ndarray:
    """`value` of each camera's station (camera_station[code_col]) in the same hour, in row order of `hours`."""
    code = hours.camera_id.map(camera_station.set_index("camera_id")[code_col])
    key = pd.MultiIndex.from_arrays([code, hours.capture_hour])
    return air_hourly.set_index(["station_code", "time"])[value].reindex(key).to_numpy(dtype=float)


def build_camera_hourly(dim_camera, fact_image, detection, weather, incident, holiday, air_hourly,
                        camera_station) -> pd.DataFrame:
    hours = camera_hour_counts(fact_image, detection)
    hours = hours.merge(dim_camera[["camera_id", "site_id", "khet_th"]], on="camera_id", how="inner")

    grid = nearest_grid(dim_camera, weather)
    w = weather.set_index(["grid_lat", "grid_lon", "time"])
    h = hours.merge(grid, on="camera_id", how="left")
    rain_key = pd.MultiIndex.from_arrays([h.grid_lat, h.grid_lon, h.capture_hour + pd.Timedelta(hours=1)])
    temp_key = pd.MultiIndex.from_arrays([h.grid_lat, h.grid_lon, h.capture_hour])
    hours["precipitation_mm"] = w.precipitation_mm.reindex(rain_key).to_numpy(dtype=float)
    hours["temperature_c"] = w.temperature_c.reindex(temp_key).to_numpy(dtype=float)
    hours["rain_station_mm"] = station_values(hours, air_hourly, camera_station,
                                              "nearest_rain_station_code", "rain_mm")
    hours["pm25"] = station_values(hours, air_hourly, camera_station, "nearest_air_station_code", "pm25")
    hours["aqi"] = np.nan

    hours = hours.merge(incident_flags(hours, camera_incident_pairs(dim_camera, incident)),
                        on=["camera_id", "capture_hour"], how="left")
    hol = set(holiday.date)
    day = hours.capture_hour.dt.date
    hours["is_holiday"] = day.isin(hol)
    hours["is_weekend"] = hours.capture_hour.dt.day_of_week >= 5
    hr = hours.capture_hour.dt.hour
    hours["is_night"] = (hr >= NIGHT_START_H) | (hr < NIGHT_END_H)
    cols = list(SCHEMAS["mart_camera_hourly"].columns)
    return hours[cols].sort_values(["camera_id", "capture_hour"]).reset_index(drop=True)


# ---------------------------------------------------------------- mart_district_daily
def build_district_daily(camera_hourly, dim_camera, weather, incident, holiday, air_hourly,
                         camera_station) -> pd.DataFrame:
    ch = camera_hourly.assign(date=camera_hourly.capture_hour.dt.date, hour=camera_hourly.capture_hour.dt.hour)
    ch = ch.merge(dim_camera[["camera_id", "khet_en"]], on="camera_id")
    ch["veh_sum"] = ch.avg_total_vehicles * ch.n_images_valid      # back to per-image totals
    ch["veh_n"] = ch.n_images_valid.where(ch.avg_total_vehicles.notna(), 0)

    keys = ["khet_th", "khet_en", "date"]
    base = ch.groupby(keys).agg(n_images_valid=("n_images_valid", "sum"), veh_sum=("veh_sum", "sum"),
                                veh_n=("veh_n", "sum"))
    base["n_cameras"] = ch[ch.n_images_valid > 0].groupby(keys).camera_id.nunique().reindex(base.index).fillna(0)
    base["avg_total_vehicles"] = (base.veh_sum / base.veh_n).where(base.veh_n > 0)

    by_hour = ch.groupby([*keys, "hour"])[["veh_sum", "veh_n"]].sum()
    by_hour = (by_hour.veh_sum / by_hour.veh_n).where(by_hour.veh_n > 0).dropna()
    peak = by_hour.groupby(level=keys).idxmax().map(lambda t: t[-1]) if len(by_hour) else pd.Series(dtype=int)
    base["peak_hour"] = peak.reindex(base.index).astype("Int64")

    # daily rain: full-day sum per camera's grid cell (all 24 h, not only image hours), then mean in khet
    grid = nearest_grid(dim_camera, weather).merge(dim_camera[["camera_id", "khet_th"]], on="camera_id")
    w = weather.assign(date=(weather.time - pd.Timedelta(hours=1)).dt.date)  # label T covers (T-1h, T]
    rain_cell = w.groupby(["grid_lat", "grid_lon", "date"]).precipitation_mm.sum().reset_index()
    rain = (grid.merge(rain_cell, on=["grid_lat", "grid_lon"]).groupby(["khet_th", "date"])
            .precipitation_mm.mean())
    base = base.reset_index()
    base["precipitation_mm"] = rain.reindex(pd.MultiIndex.from_frame(base[["khet_th", "date"]])).to_numpy()

    # daily pm25: full-day mean of each camera's station (all 24 h), then mean over cameras in the khet
    pm_day = (air_hourly.assign(date=air_hourly.time.dt.date).groupby(["station_code", "date"]).pm25.mean()
              .rename("pm25").reset_index())
    pm = (camera_station.merge(dim_camera[["camera_id", "khet_th"]], on="camera_id")
          .merge(pm_day, left_on="nearest_air_station_code", right_on="station_code")
          .groupby(["khet_th", "date"]).pm25.mean())
    base["pm25"] = pm.reindex(pd.MultiIndex.from_frame(base[["khet_th", "date"]])).to_numpy(dtype=float)

    pairs = camera_incident_pairs(dim_camera, incident).merge(dim_camera[["camera_id", "khet_th"]], on="camera_id")
    rows = []
    for (khet, day) in base[["khet_th", "date"]].itertuples(index=False):
        lo = pd.Timestamp(day, tz=config.TZ)
        p = pairs[(pairs.khet_th == khet) & (pairs.start_time < lo + pd.Timedelta(days=1)) & (pairs.stop_time >= lo)]
        rows.append(p.eid.nunique())
    base["n_incidents"] = np.array(rows, dtype="int64")

    hol = set(holiday.date)
    base["is_holiday"] = base.date.isin(hol)
    base["is_weekend"] = pd.to_datetime(base.date).dt.day_of_week >= 5
    for c in ("n_cameras", "n_images_valid"):
        base[c] = base[c].astype("int64")
    cols = list(SCHEMAS["mart_district_daily"].columns)
    return base[cols].sort_values(["khet_th", "date"]).reset_index(drop=True)


# ---------------------------------------------------------------- mart_incident
def build_incident_mart(camera_hourly, dim_camera, incident, window_h: int = INCIDENT_WINDOW_H) -> pd.DataFrame:
    """Each nearby (incident, camera) x rel_hour -window..+window; pairs with no valid image in the window
    are dropped (nothing to compare)."""
    pairs = camera_incident_pairs(dim_camera, incident)
    cols = list(SCHEMAS["mart_incident"].columns)
    if pairs.empty:
        return pd.DataFrame(columns=cols)
    rel = pd.DataFrame({"rel_hour": np.arange(-window_h, window_h + 1, dtype="int64")})
    m = pairs.merge(rel, how="cross")
    m["incident_start"] = m.start_time
    m["capture_hour"] = m.start_time.dt.floor("h") + pd.to_timedelta(m.rel_hour, unit="h")
    m = m.merge(camera_hourly[["camera_id", "capture_hour", "n_images_valid", "avg_total_vehicles"]],
                on=["camera_id", "capture_hour"], how="left")
    m["n_images_valid"] = m.n_images_valid.fillna(0).astype("int64")
    keep = m.groupby(["eid", "camera_id"]).n_images_valid.transform("sum") > 0
    return m.loc[keep, cols].sort_values(["eid", "camera_id", "rel_hour"]).reset_index(drop=True)


# ---------------------------------------------------------------- mart_traffic_validation
SURVEY_CLASS = {"car": "car", "van": "car", "bus": "bus", "minibus": "bus", "truck": "truck"}  # no three_wheeler
PERIOD_HOURS = {"07-09": range(7, 9), "09-17": range(9, 17), "17-19": range(17, 19)}


def match_junctions(survey: pd.DataFrame, dim_camera: pd.DataFrame, radius_m: float) -> pd.DataFrame:
    """Each surveyed junction position -> site of its nearest camera, if within radius_m.
    n_cameras = cameras of that site within the radius."""
    j = survey[["crossroads", "lat", "lon"]].dropna().drop_duplicates().reset_index(drop=True)
    if j.empty:
        return j.assign(site_id=pd.Series(dtype="int64"), n_cameras=pd.Series(dtype="int64"),
                        match_dist_m=pd.Series(dtype="float64"))
    d = pairwise_dist_m(j.lat, j.lon, dim_camera.latitude, dim_camera.longitude)
    sites = dim_camera.site_id.to_numpy()
    j["site_id"] = sites[d.argmin(axis=1)]
    j["match_dist_m"] = d.min(axis=1)
    j["n_cameras"] = ((d <= radius_m) & (sites[None, :] == j.site_id.to_numpy()[:, None])).sum(axis=1)
    return j[j.match_dist_m <= radius_m].reset_index(drop=True)


def _shares(values: pd.DataFrame, categories: list[str]) -> pd.DataFrame:
    v = values.reindex(columns=categories)
    total = v.sum(axis=1, min_count=len(categories))
    return v.div(total.where(total > 0), axis=0)


def _model_site_hour(camera_hourly: pd.DataFrame) -> pd.DataFrame:
    """Working-day mean of avg_car/bus/truck per (site_id, hour of day), hours 07-18."""
    h = camera_hourly.assign(hour=camera_hourly.capture_hour.dt.hour)
    h = h[~h.is_weekend & ~h.is_holiday & h.hour.between(7, 18)]
    cols = {f"avg_{c}": c for c in TRAFFIC_CATEGORIES["vehicle_type"]}
    return h.groupby(["site_id", "hour"])[list(cols)].mean().rename(columns=cols)


def _complete_mean(g: pd.DataFrame, hours: range) -> pd.DataFrame:
    """Per-site mean over `hours`; a site with any of these hours missing gets null, not a partial mean."""
    g = g[g.index.get_level_values("hour").isin(hours)].dropna()
    n = g.groupby("site_id").size()
    return g.groupby("site_id").mean()[n == len(hours)]


def build_traffic_validation(camera_hourly, dim_camera, traffic_survey, holiday, radius_m: float) -> pd.DataFrame:
    """Survey shares vs model shares per junction leg, on working days. A trend comparison, not an accuracy score:
    the survey counts vehicles passing one leg (other months), a camera counts vehicles visible in its frame.

    Both sides use car (car+van), bus (bus+minibus), truck: no motorcycles in the survey, no three-wheelers in
    the model. Period shares compare vehicles PER HOUR, because the periods last 2, 8 and 2 hours."""
    cols = list(SCHEMAS["mart_traffic_validation"].columns)
    s = traffic_survey[traffic_survey.vehicle_type.isin(list(SURVEY_CLASS))]
    working = (pd.to_datetime(s.survey_date).dt.day_of_week < 5) & ~s.survey_date.isin(set(holiday.date))
    s = s[working].merge(match_junctions(traffic_survey, dim_camera, radius_m), on=["crossroads", "lat", "lon"])
    leg = ["crossroads", "road", "site_id"]
    if s.empty:
        text = {c: pd.Series(dtype=object) for c in ("crossroads", "road", "metric", "category")}
        ints = {c: pd.Series(dtype="int64") for c in ("site_id", "n_cameras")}
        nums = {c: pd.Series(dtype="float64") for c in cols if c not in text and c not in ints}
        return pd.DataFrame({**text, **ints, **nums})[cols]
    s = s.assign(cls=s.vehicle_type.map(SURVEY_CLASS))
    info = s.groupby(leg).agg(n_cameras=("n_cameras", "max"), match_dist_m=("match_dist_m", "min"))

    by_period = s.pivot_table(index=leg, columns="period", values="count", aggfunc="sum")
    survey = {"vehicle_type": s.pivot_table(index=leg, columns="cls", values="count", aggfunc="sum"),
              "period": by_period.div(pd.Series({p: len(h) for p, h in PERIOD_HOURS.items()}), axis=1)}
    g = _model_site_hour(camera_hourly)
    model = {"vehicle_type": _complete_mean(g, range(7, 19)),
             "period": pd.DataFrame({p: _complete_mean(g, h).sum(axis=1) for p, h in PERIOD_HOURS.items()})}

    parts = []
    for metric, cats in TRAFFIC_CATEGORIES.items():
        sv = _shares(survey[metric], cats).stack(future_stack=True).rename("survey_share")
        mo = _shares(model[metric], cats).stack(future_stack=True).rename("model_share")
        sv.index.names, mo.index.names = [*leg, "category"], ["site_id", "category"]
        parts.append(sv.reset_index().merge(mo.reset_index(), on=["site_id", "category"], how="left")
                     .assign(metric=metric))
    out = pd.concat(parts, ignore_index=True).merge(info.reset_index(), on=leg)
    out["abs_diff"] = (out.survey_share - out.model_share).abs()
    return out[cols].sort_values([*leg, "metric", "category"]).reset_index(drop=True)


# ---------------------------------------------------------------- run
def build_all(dim_camera, fact_image, detection, weather, incident, holiday, air_hourly,
              camera_station, traffic_survey) -> dict[str, pd.DataFrame]:
    hourly = build_camera_hourly(dim_camera, fact_image, detection, weather, incident, holiday, air_hourly,
                                 camera_station)
    marts = {
        "dim_camera": dim_camera.merge(env_sources(dim_camera, weather, camera_station), on="camera_id",
                                       how="left", validate="one_to_one"),
        "mart_camera_hourly": hourly,
        "mart_district_daily": build_district_daily(hourly, dim_camera, weather, incident, holiday, air_hourly,
                                                    camera_station),
        "mart_incident": build_incident_mart(hourly, dim_camera, incident),
        "mart_traffic_validation": build_traffic_validation(hourly, dim_camera, traffic_survey, holiday,
                                                            config.traffic_match_radius_m()),
    }
    return {name: validate(name, df) for name, df in marts.items()}


def model_version() -> str | None:
    return os.environ.get("GOLD_MODEL_VERSION") or None


def run(detection: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    s = {n: pd.read_parquet(config.silver_path(n))
         for n in ["dim_camera", "fact_image", "weather_hourly", "incident", "holiday", "air_hourly",
                   "camera_air_station", "traffic_survey"]}
    if detection is None:
        name = "fact_detection" if config.silver_path("fact_detection").exists() else "fact_detection_fake"
        detection = pd.read_parquet(config.silver_path(name))
    marts = build_all(s["dim_camera"], s["fact_image"], detection, s["weather_hourly"], s["incident"],
                      s["holiday"], s["air_hourly"], s["camera_air_station"], s["traffic_survey"])
    for name, df in marts.items():
        write_parquet(df, config.gold_path(name))
    return marts


if __name__ == "__main__":
    for name, df in run().items():
        print(f"{name}: {len(df):,} rows -> {config.gold_path(name)}")
