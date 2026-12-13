from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np

import src.generate_routes.data.map

LAT_METERS_PER_DEG: float = 111_320.0


def haversine(coord1: tuple[float, float], coord2: tuple[float, float]) -> float:
    """Computes great-circle distance in meters between (lat1, lon1) and (lat2, lon2)."""
    lat1, lon1 = coord1
    lat2, lon2 = coord2
    earth_radius = 6371000.0  # meters

    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * earth_radius * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def get_node_coords(graph: src.generate_routes.data.map.Map, node: int) -> tuple[float, float]:
    """Extracts (latitude, longitude) from node attributes."""
    data = graph.nodes[node]
    lat = data.get("y", data.get("lat", 0.0))
    lon = data.get("x", data.get("lon", 0.0))
    return lat, lon


def get_min_edge_length(graph: src.generate_routes.data.map.Map, u: int, v: int) -> float:
    """Returns the minimal length among all parallel edges between u and v."""
    edge_dict = graph.get_edge_data(u, v)
    if not edge_dict:
        return 1.0
    return min(data.get("length", 1.0) for data in edge_dict.values())


def get_heading_rad(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """Calculates directional heading angle in radians from point 1 to point 2."""
    lat1, lon1 = p1
    lat2, lon2 = p2
    return math.atan2(lat2 - lat1, lon2 - lon1)


class AreaDistanceCalculator:
    """Calculates fast flat-earth distances in meters using a per-task reference latitude."""

    _instance: AreaDistanceCalculator | None = None

    def __init__(self) -> None:
        self._configured: bool = False
        self.ref_lat: float = 0.0
        self.lat_scale: float = LAT_METERS_PER_DEG
        self.lon_scale: float = LAT_METERS_PER_DEG

    @classmethod
    def get_instance(cls) -> AreaDistanceCalculator:
        """Returns the shared calculator instance for the current worker process."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def configure(
        self,
        ref_lat: float | None = None,
        latitudes: Iterable[float] | None = None,
    ) -> None:
        """Sets the reference latitude for the current Celery task."""
        if ref_lat is not None:
            lat0 = float(ref_lat)
        elif latitudes is not None:
            lat_list = list(latitudes)
            lat0 = float(np.mean(lat_list)) if lat_list else 0.0
        else:
            lat0 = 0.0

        self.ref_lat = lat0
        self.lat_scale = LAT_METERS_PER_DEG
        self.lon_scale = LAT_METERS_PER_DEG * math.cos(math.radians(lat0))
        self._configured = True

    def _ensure_configured(self, fallback_lat: float) -> None:
        """Falls back to a local latitude if a caller/test forgot to call configure()."""
        if not self._configured:
            self.configure(ref_lat=fallback_lat)

    def distance(self, coord1: tuple[float, float], coord2: tuple[float, float]) -> float:
        """Returns approximate distance in meters between two (lat, lon) points."""
        lat1, lon1 = coord1
        lat2, lon2 = coord2
        self._ensure_configured(0.5 * (lat1 + lat2))

        dy = (lat2 - lat1) * self.lat_scale
        dx = (lon2 - lon1) * self.lon_scale
        return math.hypot(dx, dy)

    def to_xy_array(self, coords: Iterable[tuple[float, float]]) -> np.ndarray:
        """Converts (lat, lon) pairs to an (N, 2) array of [x, y] meters for vectorized ops."""
        pts = list(coords)
        if not pts:
            return np.empty((0, 2), dtype=np.float64)

        arr = np.asarray(pts, dtype=np.float64)
        self._ensure_configured(float(np.mean(arr[:, 0])))

        out = np.empty_like(arr)
        out[:, 0] = arr[:, 1] * self.lon_scale
        out[:, 1] = arr[:, 0] * self.lat_scale
        return out

    def distances_to_point_vectorized(
        self,
        points_latlon: np.ndarray,
        target_latlon: tuple[float, float],
    ) -> np.ndarray:
        """Computes distances in meters from (N, 2) [lat, lon] points to one target (lat, lon)."""
        if len(points_latlon) == 0:
            return np.empty(0, dtype=np.float64)

        self._ensure_configured(float(np.mean(points_latlon[:, 0])))
        dy = (points_latlon[:, 0] - target_latlon[0]) * self.lat_scale
        dx = (points_latlon[:, 1] - target_latlon[1]) * self.lon_scale
        return np.hypot(dx, dy)

    def reset(self) -> None:
        """Clears task-specific configuration so the next task reconfigures cleanly."""
        self._configured = False
        self.ref_lat = 0.0
        self.lat_scale = LAT_METERS_PER_DEG
        self.lon_scale = LAT_METERS_PER_DEG
