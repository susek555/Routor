import logging
import math
from dataclasses import dataclass
from typing import Any

import networkx as nx
import numpy as np

from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator, get_heading_rad
from src.generate_routes.data.map import Map
from src.generate_routes.data.route_attributes import RouteAttributes, RouteFeature
from src.generate_routes.preferences.normalizer import FeatureNormalizer
from src.generate_routes.preferences.vectorizer_params import VectorizerParams

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _StepSample:
    mid_x: float
    mid_y: float
    heading: float
    cum_dist: float
    in_zone: bool


class Vectorizer:
    PATH_AND_TRACK_HIGHWAYS = frozenset({"footway", "path", "pedestrian", "track", "cycleway"})
    QUIET_STREET_HIGHWAYS = frozenset({"residential", "living_street", "service"})
    ROAD_HIGHWAYS = frozenset({"unclassified", "tertiary", "secondary", "primary"})
    STEPS_HIGHWAYS = frozenset({"steps"})
    SMOOTH_KERNEL = np.array([0.25, 0.5, 0.25], dtype=np.float64)

    def __init__(
        self,
        params: VectorizerParams,
        calc: AreaDistanceCalculator,
        normalizer: FeatureNormalizer | None = None,
    ) -> None:
        self.params = params
        self.calc = calc
        self.normalizer = normalizer

    def vectorize(
        self,
        original_node_path: list[int],
        raw_graph: Map,
        target_distance_m: float | None = None,
    ) -> RouteAttributes:
        """Computes raw route features and optionally runs normalization."""
        if len(original_node_path) < 2 or raw_graph is None or len(raw_graph.nodes) == 0:  # noqa: PLR2004
            return RouteAttributes.from_raw_dict({})

        raw_steps = self._collect_raw_steps(original_node_path, raw_graph)
        if not raw_steps:
            return RouteAttributes.from_raw_dict({})

        raw_metrics = self._compute_raw_metrics(raw_steps, raw_graph, target_distance_m)
        attributes = RouteAttributes.from_raw_dict(raw_metrics)
        return self.normalize(attributes)

    def normalize(self, attributes: RouteAttributes) -> RouteAttributes:
        """Placeholder for feature normalization once real-world data distribution is available."""
        if self.normalizer is None:
            return attributes
        return self.normalizer.normalize_attributes(attributes)

    def _compute_raw_metrics(
        self,
        raw_steps: list[tuple[int, int, dict[str, Any]]],
        raw_graph: Map,
        target_distance_m: float | None,
    ) -> dict[str, float]:
        accum = self._accumulate_step_stats(raw_steps, raw_graph)
        total_len_m = accum["total_len_m"]
        safe_len_m = max(total_len_m, self.params.eps)
        safe_dist_km = max(total_len_m / self.params.meters_per_km, self.params.eps)
        target_m = target_distance_m if target_distance_m and target_distance_m > 0.0 else total_len_m

        elev_gain_m, max_grade_abs = self._compute_windowed_slope_stats(accum["dist_elev_samples"])
        turn_rad_per_km, overlap_ratio = self._compute_turn_and_overlap_raw(
            raw_steps=raw_steps,
            raw_graph=raw_graph,
            total_len_m=total_len_m,
        )
        loop_area_m2 = self._polygon_area_m2(accum["xy_points"])
        loop_area_km2 = loop_area_m2 / self.params.m2_per_km2

        degrees = accum["node_degrees"]
        mean_deg = float(np.mean(degrees)) if degrees else 0.0

        metrics = {
            RouteFeature.DIST_ERR_REL: abs(total_len_m - target_m) / max(target_m, 1.0),
            RouteFeature.SHARE_PATH_TRACK: accum["len_path_track"] / safe_len_m,
            RouteFeature.SHARE_QUIET_STREET: accum["len_quiet"] / safe_len_m,
            RouteFeature.SHARE_ROAD: accum["len_road"] / safe_len_m,
            RouteFeature.SHARE_STEPS: accum["len_steps"] / safe_len_m,
            RouteFeature.ELEVATION_GAIN_PER_KM: elev_gain_m / safe_dist_km,
            RouteFeature.MAX_GRADE_ABS: max_grade_abs,
            RouteFeature.TURN_RAD_PER_KM: turn_rad_per_km,
            RouteFeature.OVERLAP_RATIO: overlap_ratio,
            RouteFeature.MEAN_NODE_DEGREE: mean_deg,
            RouteFeature.LOOP_AREA_PER_KM: loop_area_km2 / safe_dist_km,
            RouteFeature.LOOP_COMPACTNESS: (4.0 * math.pi * loop_area_m2) / max(total_len_m * total_len_m, 1.0),
        }
        return {feature.value: float(value) for feature, value in metrics.items()}

    def _accumulate_step_stats(
        self,
        raw_steps: list[tuple[int, int, dict[str, Any]]],
        raw_graph: Map,
    ) -> dict[str, Any]:
        xy_points: list[tuple[float, float]] = []
        first_xy = self._node_to_xy(raw_graph, raw_steps[0][0])
        if first_xy is not None:
            xy_points.append(first_xy)

        dist_elev_samples: list[tuple[float, float]] = []
        start_elev = self._node_to_elev(raw_graph, raw_steps[0][0])
        if start_elev is not None:
            dist_elev_samples.append((0.0, start_elev))

        state: dict[str, Any] = {
            "total_len_m": 0.0,
            "len_path_track": 0.0,
            "len_quiet": 0.0,
            "len_road": 0.0,
            "len_steps": 0.0,
            "node_degrees": [],
            "xy_points": xy_points,
            "dist_elev_samples": dist_elev_samples,
        }

        for u, v, edge_attrs in raw_steps:
            self._apply_single_step(state, raw_graph, u, v, edge_attrs)

        return state

    def _apply_single_step(
        self,
        state: dict[str, Any],
        raw_graph: Map,
        u: int,
        v: int,
        edge_attrs: dict[str, Any],
    ) -> None:
        xy_u = self._node_to_xy(raw_graph, u)
        xy_v = self._node_to_xy(raw_graph, v)
        if xy_v is not None:
            state["xy_points"].append(xy_v)

        edge_len = self._resolve_edge_length(edge_attrs, xy_u, xy_v)
        state["total_len_m"] += edge_len

        hw = self._normalize_hw(edge_attrs.get("highway"))
        self._add_highway_length(state, hw, edge_len)

        elev_v = self._node_to_elev(raw_graph, v)
        if elev_v is not None:
            state["dist_elev_samples"].append((state["total_len_m"], elev_v))

        if u in raw_graph:
            neighbors = (set(raw_graph.predecessors(u)) | set(raw_graph.successors(u))) - {u}
            state["node_degrees"].append(float(len(neighbors)))

    def _resolve_edge_length(
        self,
        edge_attrs: dict[str, Any],
        xy_u: tuple[float, float] | None,
        xy_v: tuple[float, float] | None,
    ) -> float:
        edge_len = float(edge_attrs.get("length") or 0.0)
        if edge_len <= 0.0 and xy_u is not None and xy_v is not None:
            edge_len = math.hypot(xy_v[0] - xy_u[0], xy_v[1] - xy_u[1])
        return max(edge_len, 0.0)

    def _add_highway_length(self, state: dict[str, Any], hw: str, edge_len: float) -> None:
        if hw in self.PATH_AND_TRACK_HIGHWAYS:
            state["len_path_track"] += edge_len
        elif hw in self.QUIET_STREET_HIGHWAYS:
            state["len_quiet"] += edge_len
        elif hw in self.ROAD_HIGHWAYS:
            state["len_road"] += edge_len
        elif hw in self.STEPS_HIGHWAYS:
            state["len_steps"] += edge_len

    def _collect_raw_steps(
        self, original_node_path: list[int], raw_graph: Map
    ) -> list[tuple[int, int, dict[str, Any]]]:
        steps: list[tuple[int, int, dict[str, Any]]] = []
        for u, v in zip(original_node_path[:-1], original_node_path[1:], strict=False):
            if u == v:
                continue
            direct = self._best_edge_dict(raw_graph, u, v)
            if direct is not None:
                steps.append((u, v, direct))
                continue
            steps.extend(self._shortest_subpath_steps(raw_graph, u, v))
        return steps

    def _shortest_subpath_steps(self, raw_graph: Map, u: int, v: int) -> list[tuple[int, int, dict[str, Any]]]:
        if u not in raw_graph or v not in raw_graph:
            return []
        try:
            sub_nodes = nx.shortest_path(raw_graph, u, v, weight="length")
        except nx.NetworkXNoPath:
            logger.debug("No path between nodes %s and %s in raw_graph.", u, v)
            return []

        result: list[tuple[int, int, dict[str, Any]]] = []
        for su, sv in zip(sub_nodes[:-1], sub_nodes[1:], strict=False):
            sd = self._best_edge_dict(raw_graph, su, sv)
            if sd is not None:
                result.append((su, sv, sd))
        return result

    def _compute_windowed_slope_stats(self, samples_dist_elev: list[tuple[float, float]]) -> tuple[float, float]:
        if len(samples_dist_elev) < 2:  # noqa: PLR2004
            return 0.0, 0.0

        elevs = np.array([e for _, e in samples_dist_elev], dtype=np.float64)
        dists = np.array([d for d, _ in samples_dist_elev], dtype=np.float64)
        smooth_elev = np.convolve(np.pad(elevs, 1, mode="edge"), self.SMOOTH_KERNEL, mode="valid")
        elevation_gain_m = float(np.sum(np.maximum(0.0, np.diff(smooth_elev))))

        window_m = self.params.slope_window_meters
        min_seg_len = max(self.params.min_window_length_meters, self.params.min_window_sample_ratio * window_m)
        weighted_grade_sum = 0.0
        weighted_len_sum = 0.0
        window_grades: list[float] = []

        j = 0
        for i in range(len(dists)):
            while j + 1 < len(dists) and (dists[j + 1] - dists[i]) < window_m:
                j += 1
            seg_len = float(dists[j] - dists[i])
            if seg_len >= min_seg_len:
                grade = abs(float(smooth_elev[j] - smooth_elev[i])) / seg_len
                weighted_grade_sum += grade * seg_len
                weighted_len_sum += seg_len
                window_grades.append(grade)

        if not window_grades or weighted_len_sum <= self.params.eps:
            total_len = max(float(dists[-1] - dists[0]), 1.0)
            fallback_grade = abs(float(smooth_elev[-1] - smooth_elev[0])) / total_len
            return elevation_gain_m, fallback_grade

        p_grade = float(np.percentile(np.asarray(window_grades, dtype=np.float64), self.params.slope_percentile))
        return elevation_gain_m, p_grade

    def _compute_turn_and_overlap_raw(
        self,
        raw_steps: list[tuple[int, int, dict[str, Any]]],
        raw_graph: Map,
        total_len_m: float,
    ) -> tuple[float, float]:
        if not raw_steps or total_len_m <= self.params.eps:
            return 0.0, 0.0

        start_x, start_y = self._start_xy(raw_graph, raw_steps[0][0])
        total_turn_rad = 0.0
        prev_heading: float | None = None
        visited_edges: set[frozenset[int]] = set()
        history: list[_StepSample] = []
        cum_dist = 0.0
        flagged_overlap_m = 0.0

        for u, v, edge_attrs in raw_steps:
            c_u = self._node_to_latlon(raw_graph, u)
            c_v = self._node_to_latlon(raw_graph, v)
            edge_len, curr_heading = self._step_length_and_heading(edge_attrs, c_u, c_v)

            if prev_heading is not None and curr_heading is not None:
                total_turn_rad += self._angular_diff_rad(curr_heading, prev_heading)
            if curr_heading is not None:
                prev_heading = curr_heading

            if c_u is not None and c_v is not None and curr_heading is not None and edge_len > 0.0:
                mid_x, mid_y = self._midpoint_xy(c_u, c_v)
                sample = _StepSample(
                    mid_x=mid_x,
                    mid_y=mid_y,
                    heading=curr_heading,
                    cum_dist=cum_dist,
                    in_zone=self._is_in_exclusion_zone(mid_x, mid_y, start_x, start_y),
                )
                edge_key = frozenset((u, v))

                if not sample.in_zone and self._is_overlap_step(edge_key, sample, visited_edges, history):
                    flagged_overlap_m += edge_len

                visited_edges.add(edge_key)
                history.append(sample)

            cum_dist += edge_len

        dist_km = max(total_len_m / self.params.meters_per_km, self.params.eps)
        return float(total_turn_rad / dist_km), float(flagged_overlap_m / total_len_m)

    def _start_xy(self, raw_graph: Map, start_node: int) -> tuple[float, float]:
        first_ll = self._node_to_latlon(raw_graph, start_node) or (0.0, 0.0)
        self.calc._ensure_configured(first_ll[0])
        return (first_ll[1] * self.calc.lon_scale, first_ll[0] * self.calc.lat_scale)

    def _step_length_and_heading(
        self,
        edge_attrs: dict[str, Any],
        c_u: tuple[float, float] | None,
        c_v: tuple[float, float] | None,
    ) -> tuple[float, float | None]:
        edge_len = float(edge_attrs.get("length") or 0.0)
        if c_u is None or c_v is None:
            return max(edge_len, 0.0), None
        heading = get_heading_rad(c_u, c_v)
        if edge_len <= 0.0:
            edge_len = self.calc.distance(c_u, c_v)
        return max(edge_len, 0.0), heading

    def _midpoint_xy(self, c_u: tuple[float, float], c_v: tuple[float, float]) -> tuple[float, float]:
        mid_lat = 0.5 * (c_u[0] + c_v[0])
        mid_lon = 0.5 * (c_u[1] + c_v[1])
        return (mid_lon * self.calc.lon_scale, mid_lat * self.calc.lat_scale)

    def _is_in_exclusion_zone(self, mid_x: float, mid_y: float, start_x: float, start_y: float) -> bool:
        r = self.params.start_finish_exclusion_meters
        return ((mid_x - start_x) ** 2 + (mid_y - start_y) ** 2) <= (r * r)

    def _is_overlap_step(
        self,
        edge_key: frozenset[int],
        sample: _StepSample,
        visited_edges: set[frozenset[int]],
        history: list[_StepSample],
    ) -> bool:
        if edge_key in visited_edges:
            return True

        thresh_sq = self.params.corridor_threshold_meters**2
        for prev in history:
            if prev.in_zone or (sample.cum_dist - prev.cum_dist) < self.params.min_path_separation_meters:
                continue
            dx = sample.mid_x - prev.mid_x
            dy = sample.mid_y - prev.mid_y
            if (dx * dx + dy * dy) >= thresh_sq:
                continue
            if self._angular_diff_rad(sample.heading, prev.heading) < self.params.antiparallel_min_rad:
                continue
            conn_heading = math.atan2(dy, dx)
            cross_ang = abs(self._angular_diff_rad(sample.heading, conn_heading) - (math.pi * 0.5))
            if cross_ang < self.params.max_perpendicular_deviation_rad:
                return True
        return False

    def _node_to_latlon(self, raw_graph: Map, node_id: int) -> tuple[float, float] | None:
        if node_id not in raw_graph.nodes:
            return None
        nd = raw_graph.nodes[node_id]
        lat = nd.get("y", nd.get("lat"))
        lon = nd.get("x", nd.get("lon"))
        if lat is None or lon is None:
            return None
        return (float(lat), float(lon))

    def _node_to_xy(self, raw_graph: Map, node_id: int) -> tuple[float, float] | None:
        ll = self._node_to_latlon(raw_graph, node_id)
        if ll is None:
            return None
        self.calc._ensure_configured(ll[0])
        return (ll[1] * self.calc.lon_scale, ll[0] * self.calc.lat_scale)

    @staticmethod
    def _node_to_elev(raw_graph: Map, node_id: int) -> float | None:
        if node_id not in raw_graph.nodes:
            return None
        ev = raw_graph.nodes[node_id].get("elevation")
        if ev is None or (isinstance(ev, float) and math.isnan(ev)):
            return None
        return float(ev)

    @staticmethod
    def _best_edge_dict(raw_graph: Map, u: int, v: int) -> dict[str, Any] | None:
        if not raw_graph.has_edge(u, v):
            return None
        bundle = raw_graph.get_edge_data(u, v)
        if not bundle:
            return None
        return min(bundle.values(), key=lambda d: float(d.get("length") or 0.0))

    @staticmethod
    def _angular_diff_rad(a: float, b: float) -> float:
        diff = abs(a - b)
        return (2.0 * math.pi - diff) if diff > math.pi else diff

    @staticmethod
    def _normalize_hw(raw_val: Any) -> str:
        if raw_val is None or (isinstance(raw_val, float) and math.isnan(raw_val)):
            return "unknown"
        if isinstance(raw_val, (list, tuple, set)):
            for item in raw_val:
                s = str(item).strip().lower()
                if s:
                    return s
            return "unknown"
        s = str(raw_val).strip().lower()
        return s if s else "unknown"

    @staticmethod
    def _polygon_area_m2(coords_xy: list[tuple[float, float]]) -> float:
        if len(coords_xy) < 3:  # noqa: PLR2004
            return 0.0
        area2 = 0.0
        n = len(coords_xy)
        for i in range(n):
            x1, y1 = coords_xy[i]
            x2, y2 = coords_xy[(i + 1) % n]
            area2 += x1 * y2 - x2 * y1
        return abs(area2) * 0.5
