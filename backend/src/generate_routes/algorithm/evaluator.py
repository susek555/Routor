import math

import numpy as np

from src.generate_routes.algorithm.common_utils import (
    AreaDistanceCalculator,
    get_heading_rad,
    get_min_edge_length,
    get_node_coords,
)
from src.generate_routes.algorithm.evaluator_params import EvaluationBreakdown, EvaluatorParams
from src.generate_routes.data.map import Map


class _HistoryBuffer:
    """Dynamically resizing NumPy array buffer for historical route samples."""

    def __init__(self, initial_capacity: int = 256):
        self._cap = max(64, initial_capacity)
        self.size = 0
        self.x = np.empty(self._cap, dtype=np.float64)
        self.y = np.empty(self._cap, dtype=np.float64)
        self.heading = np.empty(self._cap, dtype=np.float64)
        self.cum_dist = np.empty(self._cap, dtype=np.float64)
        self.in_zone = np.empty(self._cap, dtype=bool)

    def _ensure_capacity(self, extra: int) -> None:
        needed = self.size + extra
        if needed <= self._cap:
            return
        while self._cap < needed:
            self._cap *= 2

        for attr in ("x", "y", "heading", "cum_dist", "in_zone"):
            old = getattr(self, attr)
            new = np.empty(self._cap, dtype=old.dtype)
            new[: self.size] = old[: self.size]
            setattr(self, attr, new)

    def append_many(
        self,
        xs: np.ndarray,
        ys: np.ndarray,
        heading: float,
        cum_dist: float,
        in_zones: np.ndarray,
    ) -> None:
        n = len(xs)
        if n == 0:
            return
        self._ensure_capacity(n)
        sl = slice(self.size, self.size + n)
        self.x[sl] = xs
        self.y[sl] = ys
        self.heading[sl] = heading
        self.cum_dist[sl] = cum_dist
        self.in_zone[sl] = in_zones
        self.size += n


class RouteEvaluator:
    """Evaluates the global fitness of a candidate loop with spatial overlap detection."""

    def __init__(
        self,
        stage_graphs: list[Map],
        target_distance: float,
        params: EvaluatorParams,
    ):
        self.stage_graphs = stage_graphs
        self.target_distance = max(target_distance, 1.0)
        self.params = params
        self.dist_calc = AreaDistanceCalculator.get_instance()

        self.node_coord_cache: dict[int, tuple[float, float]] = {}
        # Cache format: (samples_latlon, samples_xy_arr, edge_len)
        self.edge_info_cache: dict[tuple[int, int], tuple[list[tuple[float, float]], np.ndarray, float]] = {}
        self._build_edge_cache()

    def _interpolate_edge_points(
        self,
        c_u: tuple[float, float],
        c_v: tuple[float, float],
        edge_len: float,
    ) -> list[tuple[float, float]]:
        """Generates equidistant sample points along an edge to prevent missing long segments."""
        if edge_len <= self.params.edge_sample_step_meters:
            return [((c_u[0] + c_v[0]) / 2.0, (c_u[1] + c_v[1]) / 2.0)]

        num_samples = max(2, int(edge_len / self.params.edge_sample_step_meters))
        points: list[tuple[float, float]] = []
        d_lat = c_v[0] - c_u[0]
        d_lon = c_v[1] - c_u[1]
        for i in range(1, num_samples):
            fraction = i / float(num_samples)
            points.append((c_u[0] + fraction * d_lat, c_u[1] + fraction * d_lon))
        return points

    def _build_edge_cache(self) -> None:
        """Precomputes sample points, local meter coordinates, and lengths for all edges."""
        raw_edges: list[tuple[int, int, list[tuple[float, float]], float]] = []

        for graph in self.stage_graphs:
            for node in graph.nodes():
                if node not in self.node_coord_cache:
                    self.node_coord_cache[node] = get_node_coords(graph, node)

            for u, v in graph.edges():
                if (u, v) in self.edge_info_cache:
                    continue
                edge_len = get_min_edge_length(graph, u, v)
                c_u = self.node_coord_cache[u]
                c_v = self.node_coord_cache[v]
                samples = self._interpolate_edge_points(c_u, c_v, edge_len)
                raw_edges.append((u, v, samples, edge_len))

        for u, v, samples, edge_len in raw_edges:
            if (u, v) in self.edge_info_cache:
                continue
            xy_arr = self.dist_calc.to_xy_array(samples)
            self.edge_info_cache[(u, v)] = (samples, xy_arr, edge_len)
            self.edge_info_cache[(v, u)] = (samples, xy_arr, edge_len)

    def _to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        """Converts a single (lat, lon) pair to local (x, y) meters using the shared calculator."""
        return lon * self.dist_calc.lon_scale, lat * self.dist_calc.lat_scale

    def _exclusion_radius_meters(self) -> float:
        return self.params.start_finish_exclusion_radius_ratio * self.target_distance

    def _is_edge_in_exclusion_zone(
        self,
        samples_xy: np.ndarray,
        start_xy: tuple[float, float],
    ) -> np.ndarray:
        """Returns a boolean mask per sample indicating whether it lies inside the start/finish zone."""
        if len(samples_xy) == 0:
            return np.empty(0, dtype=bool)
        dx = samples_xy[:, 0] - start_xy[0]
        dy = samples_xy[:, 1] - start_xy[1]
        r = self._exclusion_radius_meters()
        return (dx * dx + dy * dy) <= (r * r)

    def _find_parallel_penalty_vectorized(
        self,
        samples_xy: np.ndarray,
        curr_heading: float,
        history: _HistoryBuffer,
        current_cumulative_dist: float,
        start_xy: tuple[float, float],
    ) -> float | None:
        """Checks spatial overlap across all edge samples against history using vectorized NumPy operations."""
        if history.size == 0 or len(samples_xy) == 0:
            return None

        r = self._exclusion_radius_meters()
        r_sq = r * r
        thresh = self.params.default_corridor_threshold_meters
        thresh_sq = thresh * thresh

        s_x = samples_xy[:, 0:1]
        s_y = samples_xy[:, 1:2]

        # 1. Current samples outside the protected start/finish zone
        curr_valid = ~(((s_x - start_xy[0]) ** 2 + (s_y - start_xy[1]) ** 2) <= r_sq)
        if not np.any(curr_valid):
            return None

        h_x = history.x[: history.size][None, :]
        h_y = history.y[: history.size][None, :]
        h_heading = history.heading[: history.size][None, :]
        h_cum_dist = history.cum_dist[: history.size][None, :]
        h_in_zone = history.in_zone[: history.size][None, :]

        # 2. Historical samples outside the protected start/finish zone
        prev_valid = ~h_in_zone

        # 3. Minimum along-path separation guard
        dist_ok = (current_cumulative_dist - h_cum_dist) >= self.params.min_path_separation_meters

        # 4. Squared Euclidean distance threshold in local metric coordinates
        dx = s_x - h_x
        dy = s_y - h_y
        near_ok = (dx * dx + dy * dy) < thresh_sq

        # 5. Anti-parallel heading difference
        delta_heading = np.abs(curr_heading - h_heading)
        delta_heading = np.where(delta_heading > math.pi, 2.0 * math.pi - delta_heading, delta_heading)
        antiparallel_ok = delta_heading >= self.params.antiparallel_min_rad

        cand_mask = curr_valid & prev_valid & dist_ok & near_ok & antiparallel_ok
        if not np.any(cand_mask):
            return None

        # 6. Evaluate perpendicular connector angle only for candidate pairs passing prior filters
        cand_dx = dx[cand_mask]
        cand_dy = dy[cand_mask]
        connector_heading = np.arctan2(cand_dy, cand_dx)
        angle_to_conn = np.abs(curr_heading - connector_heading)
        angle_to_conn = np.where(angle_to_conn > math.pi, 2.0 * math.pi - angle_to_conn, angle_to_conn)
        cross_angle = np.abs(angle_to_conn - (math.pi / 2.0))

        if np.any(cross_angle < self.params.max_perpendicular_deviation_rad):
            return self.params.opposite_corridor_penalty_multiplier
        return None

    def _resolve_start_coord(self, full_path: list[int]) -> tuple[float, float]:
        """Resolves the start coordinate from cache or falls back to the first sample of the first edge."""
        start_coord = self.node_coord_cache.get(full_path[0])
        if start_coord:
            return start_coord

        first_samples, _, _ = self.edge_info_cache.get(
            (full_path[0], full_path[1]),
            ([(0.0, 0.0)], np.zeros((1, 2), dtype=np.float64), 1.0),
        )
        return first_samples[0]

    def calculate_overlap_details(self, full_path: list[int]) -> tuple[float, float]:
        """Calculates out-and-back and wide corridor overlap penalties using discretized samples."""
        if len(full_path) < self.params.min_path_nodes_to_overlap:
            return 0.0, 0.0

        start_coord = self._resolve_start_coord(full_path)
        start_xy = self._to_xy(start_coord[0], start_coord[1])

        out_and_back_meters = 0.0
        parallel_overlap_meters = 0.0

        visited_edges: set[frozenset[int]] = set()
        history = _HistoryBuffer(initial_capacity=max(64, len(full_path) * 2))
        current_cumulative_dist = 0.0

        for u, v in zip(full_path, full_path[1:], strict=False):
            if u == v:
                continue

            edge_key = frozenset((u, v))
            _, samples_xy, edge_len = self.edge_info_cache.get(
                (u, v),
                ([(0.0, 0.0)], np.zeros((1, 2), dtype=np.float64), 1.0),
            )

            c_u = self.node_coord_cache.get(u, (0.0, 0.0))
            c_v = self.node_coord_cache.get(v, (0.0, 0.0))
            curr_heading = get_heading_rad(c_u, c_v)

            in_zone_mask = self._is_edge_in_exclusion_zone(samples_xy, start_xy)
            is_edge_protected = bool(np.any(in_zone_mask))

            # Penalize only if the edge is outside the protected start/finish zone
            if not is_edge_protected:
                if edge_key in visited_edges:
                    out_and_back_meters += edge_len * self.params.out_and_back_penalty_multiplier
                else:
                    penalty_mult = self._find_parallel_penalty_vectorized(
                        samples_xy=samples_xy,
                        curr_heading=curr_heading,
                        history=history,
                        current_cumulative_dist=current_cumulative_dist,
                        start_xy=start_xy,
                    )
                    if penalty_mult is not None:
                        parallel_overlap_meters += edge_len * penalty_mult

            visited_edges.add(edge_key)
            history.append_many(
                xs=samples_xy[:, 0],
                ys=samples_xy[:, 1],
                heading=curr_heading,
                cum_dist=current_cumulative_dist,
                in_zones=in_zone_mask,
            )
            current_cumulative_dist += edge_len

        return out_and_back_meters, parallel_overlap_meters

    def _calculate_marginal_distance_penalty(self, raw_diff_ratio: float) -> float:
        """Calculates bracketed distance penalty with tolerance window."""
        if raw_diff_ratio <= self.params.distance_tolerance_threshold:
            return raw_diff_ratio * self.params.under_threshold_weight

        base_bracket = self.params.distance_tolerance_threshold * self.params.under_threshold_weight
        excess = raw_diff_ratio - self.params.distance_tolerance_threshold
        return base_bracket + (excess * self.params.over_threshold_weight)

    def _calculate_marginal_overlap_penalty(self, raw_overlap_ratio: float) -> float:
        """Calculates bracketed overlap penalty forgiving minor network intersections."""
        if raw_overlap_ratio <= self.params.overlap_tolerance_ratio:
            return raw_overlap_ratio * self.params.overlap_under_threshold_weight

        base_bracket = self.params.overlap_tolerance_ratio * self.params.overlap_under_threshold_weight
        excess = raw_overlap_ratio - self.params.overlap_tolerance_ratio
        return base_bracket + (excess * self.params.overlap_over_threshold_weight)

    def evaluate_with_breakdown(
        self,
        full_path: list[int],
        total_distance: float,
    ) -> EvaluationBreakdown:
        """Returns a detailed breakdown of the fitness evaluation for a candidate route."""
        if not full_path or full_path[0] != full_path[-1]:
            return EvaluationBreakdown(
                total_distance=total_distance,
                target_distance=self.target_distance,
                dist_error_ratio=1.0,
                dist_penalty_term=0.0,
                out_and_back_meters=0.0,
                parallel_overlap_meters=0.0,
                total_overlap_meters=0.0,
                overlap_penalty_term=0.0,
                denominator=float("inf"),
                fitness=0.0,
            )

        raw_diff_ratio = abs(total_distance - self.target_distance) / self.target_distance
        effective_dist_penalty = self._calculate_marginal_distance_penalty(raw_diff_ratio)
        dist_penalty_term = self.params.distance_penalty_weight * effective_dist_penalty

        out_and_back, parallel = self.calculate_overlap_details(full_path)
        total_overlap = out_and_back + parallel
        raw_overlap_ratio = total_overlap / self.target_distance
        effective_overlap_penalty = self._calculate_marginal_overlap_penalty(raw_overlap_ratio)
        overlap_penalty_term = self.params.overlap_penalty_weight * effective_overlap_penalty

        denominator = 1.0 + dist_penalty_term + overlap_penalty_term
        fitness = float(1.0 / denominator)

        return EvaluationBreakdown(
            total_distance=total_distance,
            target_distance=self.target_distance,
            dist_error_ratio=raw_diff_ratio,
            dist_penalty_term=dist_penalty_term,
            out_and_back_meters=out_and_back,
            parallel_overlap_meters=parallel,
            total_overlap_meters=total_overlap,
            overlap_penalty_term=overlap_penalty_term,
            denominator=denominator,
            fitness=fitness,
        )

    def evaluate(
        self,
        full_path: list[int],
        total_distance: float = 0.0,
    ) -> float:
        """Calculates normalized global fitness score."""
        return self.evaluate_with_breakdown(full_path, total_distance).fitness
