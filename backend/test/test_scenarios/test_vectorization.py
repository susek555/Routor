import logging
import math
import os
import time

import folium
import networkx as nx
import numpy as np
from folium import LayerControl

from src.generate_routes.algorithm.checkpoint_refiner import CheckpointRefiner
from src.generate_routes.algorithm.checkpoints_generator import CheckpointsGenerator
from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator, get_heading_rad, haversine
from src.generate_routes.algorithm.evaluator import RouteEvaluator
from src.generate_routes.algorithm.evaluator_params import BoundingBoxEnum, EvaluatorParams
from src.generate_routes.algorithm.snapper import Snapper
from src.generate_routes.algorithm.subgrapher import Subgrapher
from src.generate_routes.algorithm.vns.vns_generator import VNSLoopGenerator
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.graph_builder.graph_builder import GraphBuilder
from src.generate_routes.graph_builder.graph_converter import GraphConverter

logging.basicConfig(level=logging.INFO)

ESRI_SATELLITE = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
ESRI_ATTR = "Esri World Imagery"
ROUTE_PALETTE = ["#00E5FF", "#FF0055", "#76FF03", "#FFD600", "#D500F9"]

PATH_AND_TRACK_HIGHWAYS = {"footway", "path", "pedestrian", "track", "cycleway"}
QUIET_STREET_HIGHWAYS = {"residential", "living_street", "service"}
ROAD_HIGHWAYS = {"unclassified", "tertiary", "secondary", "primary"}
STEPS_HIGHWAYS = {"steps"}

SLOPE_WINDOW_METERS = 50.0

# Górne progi nasycenia do normalizacji cech ciągłych do [0, 1]
NORM_CAPS = {
    "dist_err_rel": 0.50,  # 50% błędu dystansu -> 1.0
    "elevation_gain_per_km": 80.0,  # 80 m przewyższenia/km -> 1.0
    "abs_grade_mean": 0.10,  # 10% średniego nachylenia w oknie 50m -> 1.0
    "max_grade_abs": 0.15,  # 95. percentyl nachylenia w oknie 50m: 15% -> 1.0
    "turn_rad_per_km": 12.0,  # suma kątów skrętu [rad] na km -> 1.0
    "overlap_ratio": 0.25,  # 2x boost względem 0.50: 25% nakładania -> 1.0
    "hw_changes_per_km": 8.0,  # boost różnicowania: 8 zmian highway/km -> 1.0
    "loop_area_per_km": 2.0,  # 2.0 km^2 pola na km trasy -> 1.0
    "loop_compactness": 1.0,  # już w [0, 1] (dla koła = 1.0)
}

FEATURE_NAMES = [
    "dist_err_rel",
    "share_path_track",
    "share_quiet_street",
    "share_road",
    "share_steps",
    "elevation_gain_per_km",
    "abs_grade_mean",
    "max_grade_abs",
    "turn_rad_per_km",
    "overlap_ratio",
    "mean_node_degree",
    "hw_changes_per_km",
    "loop_area_per_km",
    "loop_compactness",
]


def _clip01(val: float) -> float:
    if math.isnan(val) or math.isinf(val):
        return 0.0
    return float(max(0.0, min(1.0, val)))


def _boost_steps_norm(share_steps_raw: float) -> float:
    """Lekko wzmacnia udział schodów, jeśli występują, zachowując 0.0 dla braku schodów."""
    if share_steps_raw <= 0.0:
        return 0.0
    return _clip01((share_steps_raw * 5.0) ** 0.65)


def _scale_degree_2_to_4(deg_raw: float) -> float:
    """Mapuje średni stopień węzła: 2.0 -> 0.0, 4.0 -> 1.0 (z przycięciem do [0, 1])."""
    return _clip01((deg_raw - 2.0) / (4.0 - 2.0))


def _angular_diff_rad(a: float, b: float) -> float:
    diff = abs(a - b)
    if diff > math.pi:
        diff = 2.0 * math.pi - diff
    return diff


def _normalize_hw(raw_val) -> str:
    if raw_val is None:
        return "unknown"
    if isinstance(raw_val, float) and math.isnan(raw_val):
        return "unknown"
    if isinstance(raw_val, (list, tuple, set)):
        for item in raw_val:
            s = str(item).strip().lower()
            if s:
                return s
        return "unknown"
    s = str(raw_val).strip().lower()
    return s if s else "unknown"


def _raw_edge_dict(raw_graph: nx.MultiDiGraph, u: int, v: int) -> dict | None:
    if raw_graph is None or not raw_graph.has_edge(u, v):
        return None
    bundle = raw_graph.get_edge_data(u, v)
    if not bundle:
        return None
    best = None
    best_len = float("inf")
    for _, d in bundle.items():
        length = float(d.get("length") or 0.0)
        if length < best_len:
            best_len = length
            best = d
    return best


def _expand_to_raw_steps(
    node_path: list[int],
    raw_graph: nx.MultiDiGraph,
) -> list[tuple[int, int, dict]]:
    """Rozwija kroki ścieżki po węzłach na bezpośrednie krawędzie w raw_graph."""
    steps: list[tuple[int, int, dict]] = []
    if raw_graph is None or len(node_path) < 2:
        return steps

    for u, v in zip(node_path[:-1], node_path[1:]):
        if u == v:
            continue
        direct = _raw_edge_dict(raw_graph, u, v)
        if direct is not None:
            steps.append((u, v, direct))
            continue

        if u in raw_graph and v in raw_graph:
            try:
                sub_nodes = nx.shortest_path(raw_graph, u, v, weight="length")
                for su, sv in zip(sub_nodes[:-1], sub_nodes[1:]):
                    sd = _raw_edge_dict(raw_graph, su, sv)
                    if sd is not None:
                        steps.append((su, sv, sd))
            except nx.NetworkXNoPath:
                pass
    return steps


def _polygon_area_m2(coords_xy: list[tuple[float, float]]) -> float:
    """Pole wielokąta (shoelace) we współrzędnych lokalnych [m]."""
    if len(coords_xy) < 3:
        return 0.0
    area2 = 0.0
    n = len(coords_xy)
    for i in range(n):
        x1, y1 = coords_xy[i]
        x2, y2 = coords_xy[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
    return abs(area2) * 0.5


def _compute_windowed_slope_stats(
    samples_dist_elev: list[tuple[float, float]],
    window_m: float = SLOPE_WINDOW_METERS,
) -> tuple[float, float, float]:
    """
    Liczy wygładzone przewyższenie i nachylenia w oknie dystansowym `window_m`.
    Zwraca: (elevation_gain_m, abs_grade_mean, p95_grade_abs).
    """
    if len(samples_dist_elev) < 2:
        return 0.0, 0.0, 0.0

    elevs = np.array([e for _, e in samples_dist_elev], dtype=np.float64)
    dists = np.array([d for d, _ in samples_dist_elev], dtype=np.float64)

    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    smooth_elev = np.convolve(np.pad(elevs, 1, mode="edge"), kernel, mode="valid")

    diffs = np.diff(smooth_elev)
    elevation_gain_m = float(np.sum(np.maximum(0.0, diffs)))

    weighted_grade_sum = 0.0
    weighted_len_sum = 0.0
    window_grades: list[float] = []

    n = len(dists)
    j = 0
    for i in range(n):
        while j + 1 < n and (dists[j + 1] - dists[i]) < window_m:
            j += 1
        seg_len = float(dists[j] - dists[i])
        if seg_len >= max(10.0, 0.4 * window_m):
            dh = float(smooth_elev[j] - smooth_elev[i])
            g = abs(dh / seg_len)
            weighted_grade_sum += g * seg_len
            weighted_len_sum += seg_len
            window_grades.append(g)

    if not window_grades or weighted_len_sum <= 1e-6:
        total_len = max(float(dists[-1] - dists[0]), 1.0)
        dh_total = abs(float(smooth_elev[-1] - smooth_elev[0]))
        fallback_g = dh_total / total_len
        return elevation_gain_m, fallback_g, fallback_g

    p95_grade = float(np.percentile(np.asarray(window_grades, dtype=np.float64), 95))
    return elevation_gain_m, float(weighted_grade_sum / weighted_len_sum), p95_grade


def _compute_angular_turn_and_overlap_raw(
    raw_steps: list[tuple[int, int, dict]],
    raw_graph: nx.MultiDiGraph,
    evaluator: RouteEvaluator,
    total_len_m: float,
    ref_lat: float,
) -> tuple[float, float]:
    """
    1. Liczy sumę zmian kierunku [rad] między kolejnymi odcinkami (z użyciem get_heading_rad).
    2. Liczy udział długości trasy z powtórzonymi krawędziami / przeciwnymi korytarzami
       poza strefą start/meta (względem `total_len_m`).
    """
    if not raw_steps or total_len_m <= 1e-6:
        return 0.0, 0.0

    lat_scale = 111320.0
    lon_scale = 111320.0 * math.cos(math.radians(ref_lat))

    def node_latlon(nid: int) -> tuple[float, float] | None:
        if nid not in raw_graph.nodes:
            return None
        nd = raw_graph.nodes[nid]
        lat = nd.get("y", nd.get("lat"))
        lon = nd.get("x", nd.get("lon"))
        if lat is None or lon is None:
            return None
        return (float(lat), float(lon))

    total_turn_rad = 0.0
    prev_heading: float | None = None

    start_ll = node_latlon(raw_steps[0][0]) or (0.0, 0.0)
    start_x = start_ll[1] * lon_scale
    start_y = start_ll[0] * lat_scale
    exclusion_r = evaluator._exclusion_radius_meters()
    exclusion_sq = exclusion_r * exclusion_r

    corridor_thresh = evaluator.params.default_corridor_threshold_meters
    corridor_thresh_sq = corridor_thresh * corridor_thresh
    min_sep = evaluator.params.min_path_separation_meters
    antiparallel_min = evaluator.params.antiparallel_min_rad
    perp_dev_max = evaluator.params.max_perpendicular_deviation_rad

    visited_edges: set[frozenset[int]] = set()
    history: list[tuple[float, float, float, float, bool]] = []
    cum_dist = 0.0
    flagged_overlap_m = 0.0

    for u, v, d in raw_steps:
        c_u = node_latlon(u)
        c_v = node_latlon(v)
        edge_len = float(d.get("length") or 0.0)

        curr_heading: float | None = None
        if c_u is not None and c_v is not None:
            curr_heading = get_heading_rad(c_u, c_v)
            if edge_len <= 0.0:
                dx_m = (c_v[1] - c_u[1]) * lon_scale
                dy_m = (c_v[0] - c_u[0]) * lat_scale
                edge_len = math.hypot(dx_m, dy_m)
            if prev_heading is not None:
                total_turn_rad += _angular_diff_rad(curr_heading, prev_heading)
            prev_heading = curr_heading

        edge_len = max(edge_len, 0.0)

        if c_u is not None and c_v is not None and curr_heading is not None and edge_len > 0.0:
            mid_x = ((c_u[1] + c_v[1]) * 0.5) * lon_scale
            mid_y = ((c_u[0] + c_v[0]) * 0.5) * lat_scale
            in_zone = ((mid_x - start_x) ** 2 + (mid_y - start_y) ** 2) <= exclusion_sq
            edge_key = frozenset((u, v))

            is_flagged = False
            if not in_zone:
                if edge_key in visited_edges:
                    is_flagged = True
                else:
                    for hx, hy, h_heading, h_cum, h_in_zone in history:
                        if h_in_zone:
                            continue
                        if (cum_dist - h_cum) < min_sep:
                            continue
                        dx = mid_x - hx
                        dy = mid_y - hy
                        d_sq = dx * dx + dy * dy
                        if d_sq < corridor_thresh_sq:
                            d_heading = _angular_diff_rad(curr_heading, h_heading)
                            if d_heading >= antiparallel_min:
                                conn_heading = math.atan2(dy, dx)
                                ang_to_conn = _angular_diff_rad(curr_heading, conn_heading)
                                cross_ang = abs(ang_to_conn - (math.pi * 0.5))
                                if cross_ang < perp_dev_max:
                                    is_flagged = True
                                    break

            if is_flagged:
                flagged_overlap_m += edge_len

            visited_edges.add(edge_key)
            history.append((mid_x, mid_y, curr_heading, cum_dist, in_zone))

        cum_dist += edge_len

    dist_km = max(total_len_m / 1000.0, 1e-6)
    turn_rad_per_km = total_turn_rad / dist_km
    overlap_ratio = flagged_overlap_m / total_len_m
    return float(turn_rad_per_km), float(overlap_ratio)


def vectorize_route(
    node_path: list[int],
    raw_graph: nx.MultiDiGraph,
    undirected_raw_graph: nx.Graph,
    evaluator: RouteEvaluator,
    target_distance_m: float,
    ref_lat: float,
) -> tuple[np.ndarray, dict[str, float], dict[str, float]]:
    """
    Liczy wektor cech trasy wyłącznie na podstawie raw_graph (z elementami kątowo-przestrzennymi).
    Zwraca: (vec_norm, norm_map, raw_map).
    """
    raw_steps = _expand_to_raw_steps(node_path, raw_graph)
    if not raw_steps:
        zeros = np.zeros(len(FEATURE_NAMES), dtype=np.float32)
        empty_dict = dict(zip(FEATURE_NAMES, zeros.tolist()))
        return zeros, empty_dict, empty_dict

    lat_scale = 111320.0
    lon_scale = 111320.0 * math.cos(math.radians(ref_lat))

    def to_xy(node_id: int) -> tuple[float, float] | None:
        if node_id not in raw_graph.nodes:
            return None
        nd = raw_graph.nodes[node_id]
        lat = nd.get("y", nd.get("lat"))
        lon = nd.get("x", nd.get("lon"))
        if lat is None or lon is None:
            return None
        return (float(lon) * lon_scale, float(lat) * lat_scale)

    def to_elev(node_id: int) -> float | None:
        if node_id not in raw_graph.nodes:
            return None
        ev = raw_graph.nodes[node_id].get("elevation")
        if ev is None or (isinstance(ev, float) and math.isnan(ev)):
            return None
        return float(ev)

    total_len_m = 0.0
    len_path_track = 0.0
    len_quiet = 0.0
    len_road = 0.0
    len_steps = 0.0

    hw_changes = 0
    prev_hw: str | None = None

    node_degrees: list[float] = []
    xy_points: list[tuple[float, float]] = []
    dist_elev_samples: list[tuple[float, float]] = []

    first_xy = to_xy(raw_steps[0][0])
    if first_xy is not None:
        xy_points.append(first_xy)

    start_elev = to_elev(raw_steps[0][0])
    if start_elev is not None:
        dist_elev_samples.append((0.0, start_elev))

    for u, v, d in raw_steps:
        xy_u = to_xy(u)
        xy_v = to_xy(v)
        if xy_v is not None:
            xy_points.append(xy_v)

        edge_len = float(d.get("length") or 0.0)
        if edge_len <= 0.0 and xy_u is not None and xy_v is not None:
            edge_len = math.hypot(xy_v[0] - xy_u[0], xy_v[1] - xy_u[1])
        edge_len = max(edge_len, 0.0)

        total_len_m += edge_len

        hw = _normalize_hw(d.get("highway"))
        if hw in PATH_AND_TRACK_HIGHWAYS:
            len_path_track += edge_len
        elif hw in QUIET_STREET_HIGHWAYS:
            len_quiet += edge_len
        elif hw in ROAD_HIGHWAYS:
            len_road += edge_len
        elif hw in STEPS_HIGHWAYS:
            len_steps += edge_len

        if prev_hw is not None and hw != prev_hw:
            hw_changes += 1
        prev_hw = hw

        elev_v = to_elev(v)
        if elev_v is not None:
            dist_elev_samples.append((total_len_m, elev_v))

        if u in undirected_raw_graph:
            node_degrees.append(float(undirected_raw_graph.degree(u)))

    dist_km = total_len_m / 1000.0
    safe_len_m = max(total_len_m, 1e-6)
    safe_dist_km = max(dist_km, 1e-6)

    dist_err_rel_raw = abs(total_len_m - target_distance_m) / max(target_distance_m, 1.0)
    share_path_track_raw = len_path_track / safe_len_m
    share_quiet_street_raw = len_quiet / safe_len_m
    share_road_raw = len_road / safe_len_m
    share_steps_raw = len_steps / safe_len_m

    elev_gain_m, abs_grade_mean_raw, max_grade_abs_raw = _compute_windowed_slope_stats(
        dist_elev_samples,
        window_m=SLOPE_WINDOW_METERS,
    )
    elevation_gain_per_km_raw = elev_gain_m / safe_dist_km

    turn_rad_per_km_raw, overlap_ratio_raw = _compute_angular_turn_and_overlap_raw(
        raw_steps=raw_steps,
        raw_graph=raw_graph,
        evaluator=evaluator,
        total_len_m=total_len_m,
        ref_lat=ref_lat,
    )

    mean_node_degree_raw = float(np.mean(node_degrees)) if node_degrees else 0.0
    hw_changes_per_km_raw = hw_changes / safe_dist_km

    loop_area_m2 = _polygon_area_m2(xy_points)
    loop_area_km2 = loop_area_m2 / 1_000_000.0
    loop_area_per_km_raw = loop_area_km2 / safe_dist_km
    loop_compactness_raw = (4.0 * math.pi * loop_area_m2) / max(total_len_m * total_len_m, 1.0)

    raw_map = {
        "dist_err_rel": float(dist_err_rel_raw),
        "share_path_track": float(share_path_track_raw),
        "share_quiet_street": float(share_quiet_street_raw),
        "share_road": float(share_road_raw),
        "share_steps": float(share_steps_raw),
        "elevation_gain_per_km": float(elevation_gain_per_km_raw),
        "abs_grade_mean": float(abs_grade_mean_raw),
        "max_grade_abs": float(max_grade_abs_raw),
        "turn_rad_per_km": float(turn_rad_per_km_raw),
        "overlap_ratio": float(overlap_ratio_raw),
        "mean_node_degree": float(mean_node_degree_raw),
        "hw_changes_per_km": float(hw_changes_per_km_raw),
        "loop_area_per_km": float(loop_area_per_km_raw),
        "loop_compactness": float(loop_compactness_raw),
    }

    norm_values = [
        _clip01(dist_err_rel_raw / NORM_CAPS["dist_err_rel"]),
        _clip01(share_path_track_raw),
        _clip01(share_quiet_street_raw),
        _clip01(share_road_raw),
        _boost_steps_norm(share_steps_raw),
        _clip01(elevation_gain_per_km_raw / NORM_CAPS["elevation_gain_per_km"]),
        _clip01(abs_grade_mean_raw / NORM_CAPS["abs_grade_mean"]),
        _clip01(max_grade_abs_raw / NORM_CAPS["max_grade_abs"]),
        _clip01(turn_rad_per_km_raw / NORM_CAPS["turn_rad_per_km"]),
        _clip01(overlap_ratio_raw / NORM_CAPS["overlap_ratio"]),
        _scale_degree_2_to_4(mean_node_degree_raw),
        _clip01(hw_changes_per_km_raw / NORM_CAPS["hw_changes_per_km"]),
        _clip01(loop_area_per_km_raw / NORM_CAPS["loop_area_per_km"]),
        _clip01(loop_compactness_raw / NORM_CAPS["loop_compactness"]),
    ]

    vec_norm = np.array(norm_values, dtype=np.float32)
    norm_map = dict(zip(FEATURE_NAMES, [float(v) for v in vec_norm]))
    return vec_norm, norm_map, raw_map


def print_routes_features_table(
    routes_features: list[tuple[int, dict[str, float], dict[str, float]]],
) -> None:
    if not routes_features:
        print("\n⚠️ Brak wygenerowanych tras do wektoryzacji.")
        return

    print("\n" + "=" * 118)
    print("🧬 WEKTORY CECH WYGENEROWANYCH TRAS — SKALA ZNORMALIZOWANA [0..1]")
    print("=" * 118)
    header = f"{'Cecha':<24} | " + " | ".join(f"Trasa #{idx:>2}" for idx, _, _ in routes_features)
    print(header)
    print("-" * len(header))
    for feat_name in FEATURE_NAMES:
        row_vals = " | ".join(f"{nmap[feat_name]:>9.4f}" for _, nmap, _ in routes_features)
        print(f"{feat_name:<24} | {row_vals}")

    print("\n" + "=" * 118)
    print("📐 WARTOŚCI SUROWE (PRZED NORMALIZACJĄ DO [0..1])")
    print("=" * 118)
    print(header)
    print("-" * len(header))
    for feat_name in FEATURE_NAMES:
        row_vals = " | ".join(f"{rmap[feat_name]:>9.4f}" for _, _, rmap in routes_features)
        print(f"{feat_name:<24} | {row_vals}")
    print("=" * 118 + "\n")


def create_base_map(center: GeoPoint, zoom: int = 14) -> folium.Map:
    """Tworzy bazową mapę z warstwą satelitarną Esri i OSM."""
    m = folium.Map(
        location=[center.latitude, center.longitude],
        zoom_start=zoom,
        tiles=None,
    )

    folium.TileLayer(
        tiles=ESRI_SATELLITE,
        attr=ESRI_ATTR,
        name="Esri Satellite",
        max_zoom=19,
        overlay=False,
        control=True,
    ).add_to(m)

    folium.TileLayer(
        tiles="OpenStreetMap",
        name="OpenStreetMap",
        overlay=False,
        control=True,
    ).add_to(m)

    return m


def calculate_reconstructed_distance(points: list[GeoPoint]) -> float:
    """Computes total route distance in meters from reconstructed GPS points."""
    total_dist = 0.0
    for i in range(len(points) - 1):
        p1 = (points[i].latitude, points[i].longitude)
        p2 = (points[i + 1].latitude, points[i + 1].longitude)
        total_dist += haversine(p1, p2)
    return total_dist


def plot_routes_comparison_map(
    converter: GraphConverter,
    snapped_center: GeoPoint,
    routes_data: list[dict],
    target_distance: float,
    output_html: str,
):
    """Renders Folium map with alternative VNS generated routes."""
    m = create_base_map(snapped_center, zoom=13)

    start_layer = folium.FeatureGroup(name="Punkt startowy", show=True)
    folium.Marker(
        [snapped_center.latitude, snapped_center.longitude],
        popup=f"Start: ({snapped_center.latitude:.5f}, {snapped_center.longitude:.5f})",
        icon=folium.Icon(color="green", icon="play"),
    ).add_to(start_layer)
    start_layer.add_to(m)

    for idx, item in enumerate(routes_data, start=1):
        color = ROUTE_PALETTE[(idx - 1) % len(ROUTE_PALETTE)]
        length = item["length"]
        node_path = item["path"]
        refined_cps = item["refined_checkpoints"]

        diff_meters = length - target_distance
        diff_pct = (diff_meters / target_distance) * 100.0
        sign = "+" if diff_meters >= 0 else ""

        layer_name = f"Trasa #{idx} | {length / 1000.0:.2f} km ({sign}{diff_meters:.0f} m / {sign}{diff_pct:.1f}%)"
        route_group = folium.FeatureGroup(name=layer_name, show=True)

        reconstructed_pts, _ = converter.reconstruct_route_from_node_ids(node_path)
        coords = [(p.latitude, p.longitude) for p in reconstructed_pts]

        folium.PolyLine(
            locations=coords,
            color=color,
            weight=4,
            opacity=0.85,
            tooltip=layer_name,
        ).add_to(route_group)

        for cp_idx, ref_p in enumerate(refined_cps, start=1):
            folium.CircleMarker(
                location=[ref_p.latitude, ref_p.longitude],
                radius=5,
                color="#FFFFFF",
                weight=1.5,
                fill=True,
                fill_color=color,
                fill_opacity=0.9,
                tooltip=f"Trasa #{idx} | CP {cp_idx}",
            ).add_to(route_group)

        route_group.add_to(m)

    LayerControl(collapsed=False).add_to(m)
    m.save(output_html)
    print(f"\n🗺 Mapa porównawcza tras zapisana do: {os.path.abspath(output_html)}")


def visualize_all_routes_overlaps(
    snapped_center: GeoPoint,
    routes_data: list[dict],
    evaluator_params: EvaluatorParams,
    exclusion_radius: float,
    output_html_path: str = "routes_overlap_comparison.html",
) -> None:
    """Generates a shared Folium map for all routes with overlap detection."""
    debug_map = create_base_map(snapped_center, zoom=14)
    dist_calc = AreaDistanceCalculator.get_instance()

    zone_layer = folium.FeatureGroup(name="Strefa Start/Meta (Ochronna)", show=True)
    folium.Circle(
        location=[snapped_center.latitude, snapped_center.longitude],
        radius=exclusion_radius,
        color="#28a745",
        fill=True,
        fill_opacity=0.2,
        tooltip=f"Start/Finish Protected Exclusion Zone ({exclusion_radius:.0f}m)",
    ).add_to(zone_layer)
    folium.Marker(
        [snapped_center.latitude, snapped_center.longitude],
        popup="Start / Meta",
        icon=folium.Icon(color="green", icon="flag"),
    ).add_to(zone_layer)
    zone_layer.add_to(debug_map)

    total_out_and_back = 0
    total_opposite = 0
    start_x = snapped_center.longitude * dist_calc.lon_scale
    start_y = snapped_center.latitude * dist_calc.lat_scale
    exclusion_sq = exclusion_radius * exclusion_radius
    corridor_thresh = evaluator_params.default_corridor_threshold_meters
    corridor_thresh_sq = corridor_thresh * corridor_thresh

    def _is_xy_in_zone(x: float, y: float) -> bool:
        dx = x - start_x
        dy = y - start_y
        return (dx * dx + dy * dy) <= exclusion_sq

    def _is_perpendicular_xy(
        curr_x: float,
        curr_y: float,
        prev_x: float,
        prev_y: float,
        curr_heading: float,
    ) -> bool:
        dx = curr_x - prev_x
        dy = curr_y - prev_y
        if dx == 0.0 and dy == 0.0:
            return False
        connector_heading = math.atan2(dy, dx)
        angle_to_conn = abs(curr_heading - connector_heading)
        if angle_to_conn > math.pi:
            angle_to_conn = 2.0 * math.pi - angle_to_conn
        cross_angle = abs(angle_to_conn - (math.pi / 2.0))
        return cross_angle < evaluator_params.max_perpendicular_deviation_rad

    for idx, item in enumerate(routes_data, start=1):
        full_path: list[int] = item["path"]
        evaluator: RouteEvaluator = item["evaluator"]
        color = ROUTE_PALETTE[(idx - 1) % len(ROUTE_PALETTE)]

        if len(full_path) < evaluator_params.min_path_nodes_to_overlap:
            continue

        route_group = folium.FeatureGroup(name=f"Nakładania - Trasa #{idx}", show=(idx == 1))

        path_coords: list[tuple[float, float]] = []
        for u, v in zip(full_path[:-1], full_path[1:], strict=False):
            samples, _, _ = evaluator.edge_info_cache.get(
                (u, v),
                ([(0.0, 0.0)], np.zeros((1, 2), dtype=np.float64), 1.0),
            )
            path_coords.extend(samples)

        folium.PolyLine(
            locations=path_coords,
            color=color,
            weight=3,
            opacity=0.5,
            tooltip=f"Trasa #{idx} Path",
        ).add_to(route_group)

        visited_edges: set[frozenset[int]] = set()
        history: list[tuple[tuple[float, float], tuple[float, float], float, float, bool]] = []
        current_cumulative_dist = 0.0

        out_and_back_count = 0
        opposite_count = 0

        for i in range(len(full_path) - 1):
            u, v = full_path[i], full_path[i + 1]
            if u == v:
                continue

            edge_key = frozenset((u, v))
            samples, samples_xy, edge_len = evaluator.edge_info_cache.get(
                (u, v),
                ([(0.0, 0.0)], np.zeros((1, 2), dtype=np.float64), 1.0),
            )

            c_u = evaluator.node_coord_cache.get(u, (0.0, 0.0))
            c_v = evaluator.node_coord_cache.get(v, (0.0, 0.0))
            curr_heading = get_heading_rad(c_u, c_v)

            edge_zones = [_is_xy_in_zone(float(xy[0]), float(xy[1])) for xy in samples_xy]
            is_edge_protected = any(edge_zones)

            if edge_key in visited_edges:
                if not is_edge_protected:
                    out_and_back_count += 1
                    mid_sample = samples[len(samples) // 2]
                    folium.CircleMarker(
                        location=[mid_sample[0], mid_sample[1]],
                        radius=6,
                        color="#dc3545",
                        fill=True,
                        fill_color="#dc3545",
                        fill_opacity=0.9,
                        popup=(
                            f"<b>TRASA #{idx} - OUT-AND-BACK</b><br>"
                            f"Krok: {i}<br>Krawędź: ({u}, {v})<br>"
                            f"Długość: {edge_len:.1f}m<br>"
                            f"Kara: {evaluator_params.out_and_back_penalty_multiplier}x"
                        ),
                    ).add_to(route_group)
            else:
                if not is_edge_protected:
                    conflict_found = False
                    for pt, xy, pt_in_zone in zip(samples, samples_xy, edge_zones, strict=False):
                        if pt_in_zone:
                            continue

                        lat_m, lon_m = pt
                        curr_x = float(xy[0])
                        curr_y = float(xy[1])

                        for (prev_lat, prev_lon), (
                            prev_x,
                            prev_y,
                        ), prev_heading, prev_cum_dist, prev_in_zone in history:
                            if prev_in_zone:
                                continue

                            if (current_cumulative_dist - prev_cum_dist) < evaluator_params.min_path_separation_meters:
                                continue

                            dx = curr_x - prev_x
                            dy = curr_y - prev_y
                            dist_sq = dx * dx + dy * dy
                            if dist_sq < corridor_thresh_sq:
                                dist = math.sqrt(dist_sq)
                                delta_heading = abs(curr_heading - prev_heading)
                                if delta_heading > math.pi:
                                    delta_heading = 2.0 * math.pi - delta_heading

                                if delta_heading >= evaluator_params.antiparallel_min_rad:
                                    if _is_perpendicular_xy(curr_x, curr_y, prev_x, prev_y, curr_heading):
                                        opposite_count += 1
                                        folium.CircleMarker(
                                            location=[lat_m, lon_m],
                                            radius=5,
                                            color="#9c27b0",
                                            fill=True,
                                            fill_color="#9c27b0",
                                            fill_opacity=0.9,
                                            popup=(
                                                f"<b>TRASA #{idx} - OPPOSITE CORRIDOR</b><br>"
                                                f"Krok: {i}<br>"
                                                f"Separacja wzdłuż trasy: {current_cumulative_dist - prev_cum_dist:.1f}m<br>"
                                                f"Odległość boczna: {dist:.1f}m &lt; {corridor_thresh}m<br>"
                                                f"Kąt zwrotu: {math.degrees(delta_heading):.1f}°<br>"
                                                f"Mnożnik kary: {evaluator_params.opposite_corridor_penalty_multiplier}x"
                                            ),
                                        ).add_to(route_group)

                                        folium.PolyLine(
                                            locations=[[lat_m, lon_m], [prev_lat, prev_lon]],
                                            color="#ffc107",
                                            weight=2,
                                            dash_array="4, 6",
                                            opacity=0.8,
                                            tooltip=f"T#{idx} Konflikt korytarza: {dist:.1f}m",
                                        ).add_to(route_group)

                                        conflict_found = True
                                        break

                        if conflict_found:
                            break

            visited_edges.add(edge_key)
            for pt, xy, pt_in_zone in zip(samples, samples_xy, edge_zones, strict=False):
                history.append((pt, (float(xy[0]), float(xy[1])), curr_heading, current_cumulative_dist, pt_in_zone))

            current_cumulative_dist += edge_len

        route_group.add_to(debug_map)
        total_out_and_back += out_and_back_count
        total_opposite += opposite_count

    LayerControl(collapsed=False).add_to(debug_map)
    debug_map.save(output_html_path)

    print(
        f"\n🗺️ Zbiorcza mapa overlapów wygenerowana pod: {os.path.abspath(output_html_path)}\n"
        f"   - Łącznie Out-and-back: {total_out_and_back}\n"
        f"   - Łącznie Przeciwne korytarze (Opposite / Hairpin): {total_opposite}"
    )


def main():
    center = GeoPoint(latitude=52.23, longitude=21.00)  # WWA
    radius_meters = 10000.0
    target_distance_meters = 2.0 * radius_meters

    dist_calc = AreaDistanceCalculator.get_instance()
    dist_calc.configure(ref_lat=center.latitude)

    print("1. Pobieranie surowego grafu OSM raz dla całego obszaru...")
    raw_graph = GraphBuilder.build_graph(center, radius_meters)
    if raw_graph is None or len(raw_graph.nodes) == 0:
        print("❌ Graf jest pusty.")
        return

    undirected_raw_graph = nx.Graph(raw_graph)

    print("2. Upraszczanie grafu i usuwanie dróg prywatnych...")
    converter = GraphConverter(original_map=raw_graph)
    simple_graph = converter.convert_graph_to_algorithm()

    snapper = Snapper(raw_map=simple_graph)
    start_node_id, snapped_center = snapper.snap_point(center)
    print(f"   -> Start snap: node {start_node_id} ({snapped_center.latitude:.5f}, {snapped_center.longitude:.5f})")

    evaluator_params = EvaluatorParams(
        distance_penalty_weight=2.0,
        overlap_penalty_weight=5.0,
        bounding_box=BoundingBoxEnum.M_80.value,
    )

    vns_params = VNSParams(
        target_distance=target_distance_meters,
    )

    routes_data = []
    routes_features: list[tuple[int, dict[str, float], dict[str, float]]] = []

    print(f"\n🎯 Docelowy dystans: {target_distance_meters / 1000.0:.2f} km ({target_distance_meters:.0f} m)")
    print("=" * 80)

    for route_idx in range(1, 6):
        print(f"\n--- Generowanie Wariantu Trasy VNS #{route_idx}/5 ---")
        start_time = time.perf_counter()

        raw_checkpoints = CheckpointsGenerator.generate_checkpoints(center=center, radius=radius_meters)
        snapped_pairs = snapper.snap_points(raw_checkpoints)

        snapped_node_ids = [start_node_id] + [node_id for node_id, _ in snapped_pairs]
        snapped_checkpoints = [pt for _, pt in snapped_pairs]

        points_chain = [snapped_center] + snapped_checkpoints
        stage_subgraphs = Subgrapher.extract_subgraphs(
            map_graph=simple_graph, checkpoints=points_chain, checkpoint_node_ids=snapped_node_ids
        )

        refined_node_ids, stage_subgraphs = CheckpointRefiner.refine_stage_checkpoints(
            stage_subgraphs=stage_subgraphs,
            checkpoint_node_ids=snapped_node_ids,
            target_distance_meters=target_distance_meters,
            max_retraction_ratio=0.25,
        )

        refined_checkpoints = []
        for node_id in refined_node_ids[1:]:
            node_data = simple_graph.nodes[node_id]
            lat = node_data.get("y", node_data.get("lat"))
            lon = node_data.get("x", node_data.get("lon"))
            refined_checkpoints.append(GeoPoint(latitude=lat, longitude=lon))

        evaluator = RouteEvaluator(
            stage_graphs=stage_subgraphs,
            target_distance=target_distance_meters,
            params=evaluator_params,
        )

        vns_generator = VNSLoopGenerator(
            params=vns_params,
            checkpoints=refined_node_ids,
            stage_graphs=stage_subgraphs,
            evaluator=evaluator,
        )

        route_nodes, route_fitness = vns_generator.generate_route()
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0

        if not route_nodes:
            print("⚠️ Nie udało się wyznaczyć poprawnej pętli VNS.")
            continue

        _, actual_distance = converter.reconstruct_route_from_node_ids(route_nodes)
        vec_norm, norm_map, raw_map = vectorize_route(
            node_path=route_nodes,
            raw_graph=raw_graph,
            undirected_raw_graph=undirected_raw_graph,
            evaluator=evaluator,
            target_distance_m=target_distance_meters,
            ref_lat=center.latitude,
        )
        routes_features.append((route_idx, norm_map, raw_map))

        print(
            f"⏱️ Czas generowania: {elapsed_ms:.1f} ms | Długość: {actual_distance:.1f} m | Fitness: {route_fitness:.4f}"
        )
        print(f"🧬 Wektor cech [0..1] (shape={vec_norm.shape}): {np.round(vec_norm, 4)}")

        routes_data.append(
            {
                "path": route_nodes,
                "length": actual_distance,
                "refined_checkpoints": refined_checkpoints,
                "evaluator": evaluator,
            }
        )

    print_routes_features_table(routes_features)

    plot_routes_comparison_map(
        converter=converter,
        snapped_center=snapped_center,
        routes_data=routes_data,
        target_distance=target_distance_meters,
        output_html="test_5_different_routes_comparison_vns.html",
    )

    visualize_all_routes_overlaps(
        snapped_center=snapped_center,
        routes_data=routes_data,
        evaluator_params=evaluator_params,
        exclusion_radius=evaluator_params.start_finish_exclusion_radius_ratio * target_distance_meters,
        output_html_path="routes_overlap_comparison_vns.html",
    )


if __name__ == "__main__":
    main()
