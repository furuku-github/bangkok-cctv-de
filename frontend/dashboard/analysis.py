"""All story computations. Every function is cached and recomputed from gold, so numbers in the
UI follow the data (the numbers in docs/storytelling_th.md came from these same functions)."""

from __future__ import annotations

import math

import networkx as nx
import numpy as np
import pandas as pd
import streamlit as st
from scipy import stats
from scipy.spatial import ConvexHull
from sklearn.cluster import DBSCAN
from sklearn.metrics import adjusted_rand_score

VEH = ["avg_car", "avg_motorcycle", "avg_bus", "avg_truck"]
EARTH_M = 6_371_000


# ------------------------------------------------------------------ helpers
def padded_hull(lats, lons, pad_m: float = 250.0, n: int = 18) -> list[list[float]]:
    """Convex hull around points, padded by pad_m metres (works for 1 or 2 points too)."""
    pts = []
    for la, lo in zip(lats, lons):
        dlat = pad_m / 111_320
        dlon = pad_m / (111_320 * math.cos(math.radians(la)))
        for k in range(n):
            a = 2 * math.pi * k / n
            pts.append((lo + dlon * math.cos(a), la + dlat * math.sin(a)))
    arr = np.array(pts)
    hull = ConvexHull(arr)
    return [[float(arr[i, 0]), float(arr[i, 1])] for i in hull.vertices]


def top_khets(cam_rows: pd.DataFrame, col: str, k: int = 3) -> str:
    return "–".join(cam_rows[col].value_counts().index[:k])


def pearson(x, y) -> tuple[float, float]:
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = ~(np.isnan(x) | np.isnan(y))
    if m.sum() < 3:
        return float("nan"), float("nan")
    r, p = stats.pearsonr(x[m], y[m])
    return float(r), float(p)


# ------------------------------------------------------------------ per camera
@st.cache_data(show_spinner=False)
def camera_summary(cam: pd.DataFrame, hourly: pd.DataFrame) -> pd.DataFrame:
    h = hourly.dropna(subset=["avg_total_vehicles"])
    s = h.groupby("camera_id")[VEH + ["avg_total_vehicles"]].mean()
    wk = h.groupby(["camera_id", "is_weekend"])["avg_total_vehicles"].mean().unstack()
    s["weekday"] = wk.get(False)
    s["weekend"] = wk.get(True)
    s["weekend_ratio"] = s["weekend"] / s["weekday"]
    s["moto_share"] = s["avg_motorcycle"] / s["avg_total_vehicles"]
    out = cam.merge(s.reset_index(), on="camera_id", how="left")
    return out


@st.cache_data(show_spinner=False)
def weekday_profiles(hourly: pd.DataFrame) -> pd.DataFrame:
    """camera x hour mean vehicles on weekdays; gaps interpolated along the day."""
    h = hourly[~hourly["is_weekend"]].dropna(subset=["avg_total_vehicles"])
    prof = h.groupby(["camera_id", "hour"])["avg_total_vehicles"].mean().unstack()
    return prof.interpolate(axis=1, limit_direction="both")


@st.cache_data(show_spinner=False)
def city_by_hour(hourly: pd.DataFrame) -> pd.DataFrame:
    h = hourly.dropna(subset=["avg_total_vehicles"])
    out = h.groupby(["hour", "is_weekend"])["avg_total_vehicles"].mean().unstack()
    out.columns = ["weekday" if not c else "weekend" for c in out.columns]
    return out


# ------------------------------------------------------------------ story 1: DBSCAN areas
@st.cache_data(show_spinner=False)
def dbscan_areas(cam: pd.DataFrame, cam_volume: pd.Series, eps_m: int, min_samples: int):
    """DBSCAN on camera coordinates (haversine). Returns (labels per camera, area table)."""
    X = np.radians(cam[["latitude", "longitude"]].to_numpy())
    labels = DBSCAN(eps=eps_m / EARTH_M, min_samples=min_samples, metric="haversine").fit_predict(X)
    lab = pd.Series(labels, index=cam["camera_id"].to_numpy(), name="area")
    rows = []
    for a in sorted(set(labels) - {-1}):
        sub = cam[labels == a]
        vol = cam_volume.reindex(sub["camera_id"]).mean()
        rows.append({
            "area": int(a),
            "n": len(sub),
            "veh": float(vol),
            "khet_th": top_khets(sub, "khet_th"),
            "khet_en": top_khets(sub, "khet_en"),
            "lat": float(sub["latitude"].mean()),
            "lon": float(sub["longitude"].mean()),
            "polygon": padded_hull(sub["latitude"], sub["longitude"], pad_m=min(350, eps_m * 0.4)),
        })
    areas = pd.DataFrame(rows)
    if not areas.empty:
        areas = areas.sort_values("veh", ascending=False).reset_index(drop=True)
        areas["code"] = [f"A{i + 1}" for i in range(len(areas))]
    return lab, areas


# ------------------------------------------------------------------ story 2: weekday vs weekend
@st.cache_data(show_spinner=False)
def weekend_stats(hourly: pd.DataFrame) -> dict:
    h = hourly.dropna(subset=["avg_total_vehicles"]).copy()
    m = h.groupby("is_weekend")[VEH + ["avg_total_vehicles"]].mean()
    ratio = (m.loc[True] / m.loc[False]).to_dict()
    byh = city_by_hour(hourly)
    h["moto_share"] = h["avg_motorcycle"] / h["avg_total_vehicles"].replace(0, np.nan)
    share = h.groupby("is_weekend")["moto_share"].mean()
    morning = byh.loc[[7, 8]].mean()
    return {
        "ratio_total": ratio["avg_total_vehicles"],
        "ratio_class": {c.replace("avg_", ""): ratio[c] for c in VEH},
        "by_hour": byh,
        "h7": (float(byh.loc[7, "weekday"]), float(byh.loc[7, "weekend"])),
        "morning": (float(morning["weekday"]), float(morning["weekend"])),
        "moto_share": (float(share.loc[False]), float(share.loc[True])),
    }


@st.cache_data(show_spinner=False)
def date_hour_matrix(hourly: pd.DataFrame) -> pd.DataFrame:
    h = hourly.dropna(subset=["avg_total_vehicles"])
    return h.groupby(["date", "hour"])["avg_total_vehicles"].mean().unstack().sort_index()


# ------------------------------------------------------------------ story 3: network communities
def _knn_graph(Z: pd.DataFrame, k: int, thr: float) -> nx.Graph:
    C = np.corrcoef(Z.to_numpy())
    ids = Z.index.tolist()
    G = nx.Graph()
    G.add_nodes_from(ids)
    for i in range(len(ids)):
        for j in np.argsort(-C[i])[1:k + 1]:
            if C[i, j] > thr:
                G.add_edge(ids[i], ids[j], weight=float(C[i, j]))
    return G


@st.cache_data(show_spinner=False)
def traffic_groups(hourly: pd.DataFrame, k: int = 15, thr: float = 0.3, resolution: float = 0.5,
                   seed: int = 42, stability_runs: int = 30) -> dict:
    """Camera similarity network (weekday daily shape) + Louvain communities.

    Nodes: cameras. Edges: each camera links to its k most similar cameras when the correlation
    of their z-scored weekday hourly profiles is above thr. Groups are ordered from the most
    morning-heavy to the most evening-heavy (AM/PM ratio), so colors stay stable."""
    prof = weekday_profiles(hourly)
    Z = prof.sub(prof.mean(axis=1), axis=0).div(prof.std(axis=1).replace(0, np.nan), axis=0).fillna(0)
    G = _knn_graph(Z, k, thr)
    ids = list(G.nodes)

    def run(s):
        return nx.community.louvain_communities(G, weight="weight", resolution=resolution, seed=s)

    comms = run(seed)
    modularity = nx.community.modularity(G, comms, weight="weight")

    # order groups by AM/PM ratio (morning-heavy first)
    info = []
    for c in comms:
        p = prof.loc[sorted(c)].mean()
        am, pm = p.loc[[7, 8, 9]].mean(), p.loc[[16, 17, 18]].mean()
        info.append((am / pm if pm else np.nan, c, p))
    info.sort(key=lambda t: -t[0])
    group = {n: gi for gi, (_, c, _) in enumerate(info) for n in c}

    # stability: agreement of partitions across seeds
    def labels(cs):
        m = {n: i for i, c in enumerate(cs) for n in c}
        return [m[n] for n in ids]

    runs = [labels(run(s)) for s in range(stability_runs)]
    aris = [adjusted_rand_score(runs[i], runs[j]) for i in range(len(runs)) for j in range(i + 1, len(runs))]
    n_groups_seen = sorted({len(set(r)) for r in runs})

    edges = pd.DataFrame([(u, v, d["weight"]) for u, v, d in G.edges(data=True)], columns=["a", "b", "w"])
    profiles = pd.DataFrame({gi: p for gi, (_, _, p) in enumerate(info)}).T  # group x hour
    ampm = {gi: float(r) for gi, (r, _, _) in enumerate(info)}
    degree = dict(G.degree(weight="weight"))
    return {
        "group": pd.Series(group, name="group"),
        "edges": edges,
        "modularity": float(modularity),
        "profiles": profiles,
        "ampm": ampm,
        "ari_mean": float(np.mean(aris)) if aris else float("nan"),
        "n_groups_seen": n_groups_seen,
        "degree": pd.Series(degree),
        "n_nodes": G.number_of_nodes(),
        "n_edges": G.number_of_edges(),
    }


# ------------------------------------------------------------------ story 4: PM2.5 zones
def _equal_value_zones(piv: pd.DataFrame, min_overlap: int = 20, min_equal: float = 0.95) -> pd.Series:
    """Group cameras whose series are (almost always) identical on overlapping hours."""
    ids = piv.columns.tolist()
    A = piv.to_numpy()
    parent = list(range(len(ids)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    valid = ~np.isnan(A)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            m = valid[:, i] & valid[:, j]
            if m.sum() >= min_overlap and np.mean(np.isclose(A[m, i], A[m, j])) >= min_equal:
                parent[find(i)] = find(j)
    roots = pd.Series([find(i) for i in range(len(ids))], index=ids)
    has_data = valid.any(axis=0)
    roots[~has_data] = -1
    return roots


@st.cache_data(show_spinner=False)
def env_zones(cam: pd.DataFrame, hourly: pd.DataFrame) -> pd.DataFrame:
    """Which PM2.5 / temperature source each camera shares. Uses dim_camera.pm25_source_id /
    temp_source_id when gold provides them; otherwise infers zones from identical values."""
    out = pd.DataFrame({"camera_id": cam["camera_id"]})
    for col, src_col, name in (("pm25", "pm25_source_id", "pm_zone"),
                               ("temperature_c", "temp_source_id", "temp_zone")):
        if src_col in cam.columns:
            codes, _ = pd.factorize(cam[src_col])
            z = pd.Series(np.where(cam[src_col].isna(), -1, codes), index=cam["camera_id"])
        else:
            piv = hourly.pivot_table(index="capture_hour", columns="camera_id", values=col)
            z = _equal_value_zones(piv).reindex(cam["camera_id"]).fillna(-1)
        out[name] = out["camera_id"].map(z).astype(int)
    out["inferred"] = "pm25_source_id" not in cam.columns
    return out


@st.cache_data(show_spinner=False)
def pm_story(cam: pd.DataFrame, hourly: pd.DataFrame) -> dict:
    zones = env_zones(cam, hourly)
    h = hourly.merge(zones[["camera_id", "pm_zone"]], on="camera_id")
    hz = h[(h["pm_zone"] >= 0)].dropna(subset=["avg_total_vehicles"])

    # zone table (between-area comparison)
    zt = hz.dropna(subset=["pm25"]).groupby("pm_zone").agg(
        veh=("avg_total_vehicles", "mean"), pm=("pm25", "mean"), n=("camera_id", "nunique"))
    rows = []
    for z, r in zt.iterrows():
        sub = cam[cam["camera_id"].isin(zones.loc[zones["pm_zone"] == z, "camera_id"])]
        rows.append({"pm_zone": z, "veh": r["veh"], "pm": r["pm"], "n": int(r["n"]),
                     "name_th": top_khets(sub, "khet_th", 2), "name_en": top_khets(sub, "khet_en", 2),
                     "polygon": padded_hull(sub["latitude"], sub["longitude"], pad_m=450)})
    ztab = pd.DataFrame(rows).sort_values("pm").reset_index(drop=True)
    ztab["code"] = [f"Z{i + 1}" for i in range(len(ztab))]
    r_between, p_between = pearson(ztab["veh"], ztab["pm"])

    # within-zone, over time: anomalies vs the zone's usual level at that hour of day
    zp = hz.groupby(["pm_zone", "capture_hour"]).agg(
        veh=("avg_total_vehicles", "mean"), pm=("pm25", "first"),
        hour=("hour", "first"), date=("date", "first")).reset_index().dropna()
    for c in ("veh", "pm"):
        zp[c + "_a"] = zp[c] - zp.groupby(["pm_zone", "hour"])[c].transform("mean")
    zp = zp.sort_values(["pm_zone", "capture_hour"])
    lags = {}
    for lag in range(4):
        lead = zp.groupby(["pm_zone", "date"])["pm_a"].shift(-lag)
        lags[lag] = pearson(zp["veh_a"], lead)[0]

    # temperature: within the same hour, are busier cameras warmer?
    ht = hourly.dropna(subset=["avg_total_vehicles", "temperature_c"]).copy()
    for c in ("avg_total_vehicles", "temperature_c"):
        ht[c + "_d"] = ht[c] - ht.groupby("capture_hour")[c].transform("mean")
    r_temp = pearson(ht["avg_total_vehicles_d"], ht["temperature_c_d"])[0]
    r_temp_raw = pearson(ht["avg_total_vehicles"], ht["temperature_c"])[0]

    daily = hourly.groupby("date").agg(pm=("pm25", "mean"), veh=("avg_total_vehicles", "mean"),
                                       temp=("temperature_c", "mean")).sort_index()
    return {
        "zones": zones,
        "ztab": ztab,
        "r_between": r_between,
        "p_between": p_between,
        "lags": lags,
        "r_temp_within": r_temp,
        "r_temp_raw": r_temp_raw,
        "daily": daily,
        "pm_min": float(hourly["pm25"].min()),
        "pm_max": float(hourly["pm25"].max()),
        "no_pm_cams": cam.loc[cam["camera_id"].isin(zones.loc[zones["pm_zone"] < 0, "camera_id"]), "camera_id"].tolist(),
        "n_temp_zones": int(zones.loc[zones["temp_zone"] >= 0, "temp_zone"].nunique()),
    }


# ------------------------------------------------------------------ detector validation
@st.cache_data(show_spinner=False)
def validation_summary(v: pd.DataFrame) -> dict:
    g = v.groupby(["metric", "category"])[["survey_share", "model_share", "abs_diff"]].mean()
    return {
        "by_type": g.loc["vehicle_type"].reindex(["car", "bus", "truck"]) if "vehicle_type" in g.index else None,
        "by_period": g.loc["period"] if "period" in g.index else None,
        "n_sites": int(v["site_id"].nunique()),
        "match_m": float(v["match_dist_m"].median()),
    }
