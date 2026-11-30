"""Spatial helpers. Store EPSG:4326, measure in EPSG:32647 (metres)."""
from __future__ import annotations

from typing import Any

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from src.config import CRS_METRIC, CRS_STORE

_TO_UTM = Transformer.from_crs(CRS_STORE, CRS_METRIC, always_xy=True)


def to_utm(lon, lat) -> tuple[np.ndarray, np.ndarray]:
    x, y = _TO_UTM.transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    return np.asarray(x), np.asarray(y)


def _xy_to_utm(xy: np.ndarray) -> np.ndarray:
    x, y = _TO_UTM.transform(xy[:, 0], xy[:, 1])
    return np.column_stack([x, y])


def pairwise_dist_m(lat_a, lon_a, lat_b, lon_b) -> np.ndarray:
    """Distance matrix (len(a) x len(b)) in metres."""
    xa, ya = to_utm(lon_a, lat_a)
    xb, yb = to_utm(lon_b, lat_b)
    return np.hypot(xa[:, None] - xb[None, :], ya[:, None] - yb[None, :])


def cluster_within(lat, lon, max_m: float) -> np.ndarray:
    """Union-find: points linked when <= max_m apart (transitively). Returns a label per point,
    numbered 1..k in order of first appearance."""
    n = len(lat)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    d = pairwise_dist_m(lat, lon, lat, lon)
    for i, j in zip(*np.nonzero(np.triu(d <= max_m, k=1))):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)

    roots = [find(i) for i in range(n)]
    order: dict[int, int] = {}
    for r in roots:
        order.setdefault(r, len(order) + 1)
    return np.array([order[r] for r in roots])


class AdminIndex:
    """Point -> subdistrict lookup over GeoJSON features (EPSG:4326)."""

    def __init__(self, features: list[dict[str, Any]]):
        self.props = [f["properties"] for f in features]
        self.geoms = [shape(f["geometry"]) for f in features]
        self.tree = STRtree(self.geoms)
        # metric copies for nearest-distance fallback
        self.geoms_m = [shapely.transform(g, _xy_to_utm) for g in self.geoms]

    def locate(self, lat: float, lon: float) -> tuple[dict[str, Any], str, float]:
        """Returns (properties, 'within'|'nearest', distance_m)."""
        p = Point(lon, lat)
        for i in self.tree.query(p, predicate="intersects"):
            return self.props[int(i)], "within", 0.0
        x, y = to_utm([lon], [lat])
        pm = Point(float(x[0]), float(y[0]))
        dists = [g.distance(pm) for g in self.geoms_m]
        k = int(np.argmin(dists))
        return self.props[k], "nearest", float(dists[k])

    def union(self):
        return unary_union(self.geoms)
