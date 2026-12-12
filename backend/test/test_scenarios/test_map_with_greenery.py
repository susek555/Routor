from __future__ import annotations

import os
from collections import Counter

import branca.colormap as cm
import folium
import networkx as nx
import numpy as np
import osmnx as ox
from shapely.geometry import LineString

from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.graph_builder.graph_builder import GraphBuilder

ox.settings.use_cache = False

PAVED_SURFACES = {"asphalt", "paved", "concrete", "concrete:plates", "paving_stones", "sett"}
UNPAVED_SURFACES = {
    "unpaved",
    "gravel",
    "fine_gravel",
    "compacted",
    "dirt",
    "earth",
    "ground",
    "mud",
    "sand",
    "woodchips",
}
TRAIL_HIGHWAYS = {"footway", "path", "pedestrian", "track", "cycleway"}
QUIET_HIGHWAYS = {"residential", "living_street", "service"}
BUSY_ROAD_HIGHWAYS = {"unclassified", "tertiary", "secondary", "primary"}

FEATURE_NAMES = [
    "len_km",
    "abs_grade_mean",
    "uphill_m_per_km",
    "downhill_m_per_km",
    "max_grade_abs",
    "share_paved",
    "share_unpaved",
    "share_unknown_surface",
    "share_trail_or_path",
    "share_quiet_street",
    "share_busy_road",
    "share_lit",
    "share_greenery_tag",
    "share_named",
    "surface_diversity_entropy",
    "dist_error_rel",
]


def _safe_str(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, float) and np.isnan(val):
        return None
    s = str(val).strip().lower()
    return s if s else None


def _shannon_entropy(shares: list[float]) -> float:
    """Entropia w [0, 1] dla rozkładu udziałów > 0."""
    positive = [p for p in shares if p > 1e-9]
    if len(positive) <= 1:
        return 0.0
    entropy = -sum(p * np.log(p) for p in positive)
    max_entropy = np.log(len(positive))
    return float(entropy / max_entropy) if max_entropy > 0 else 0.0


def infer_surface_group(edge_data: dict) -> str:
    """Łączy jawny tag `surface` z domyślną podpowiedzią z `highway`/`tracktype`."""
    surf = _safe_str(edge_data.get("surface"))
    hw = _safe_str(edge_data.get("highway"))
    tracktype = _safe_str(edge_data.get("tracktype"))

    if surf in PAVED_SURFACES:
        return "paved"
    if surf in UNPAVED_SURFACES:
        return "unpaved"
    if surf is not None:
        return "other_surface"

    # Fallback gdy `surface` w OSM jest puste
    if hw in {"footway", "path", "pedestrian"}:
        return "unpaved"
    if hw == "track":
        if tracktype == "grade1":
            return "paved"
        return "unpaved"
    if hw in {"residential", "tertiary", "secondary", "primary", "living_street"}:
        return "paved"

    return "unknown"


def featurize_edge(edge_data: dict) -> dict[str, float]:
    """Liczy słownik cech fizycznych i tagowych dla pojedynczej krawędzi."""
    length = float(edge_data.get("length") or 0.0)
    length = max(length, 0.0)
    length_km = length / 1000.0

    elev_chg = float(edge_data.get("elevation_change") or 0.0)
    grade = edge_data.get("grade")
    if grade is None or (isinstance(grade, float) and np.isnan(grade)):
        grade_val = (elev_chg / length) if length > 0.1 else 0.0
    else:
        grade_val = float(grade)

    # Ograniczamy skrajne artefakty DEM (np. 1-metrowe krawędzie na stromym zboczu)
    grade_val = float(np.clip(grade_val, -0.35, 0.35))
    abs_grade = abs(grade_val)

    uphill_m = max(0.0, elev_chg)
    downhill_m = max(0.0, -elev_chg)

    surf_group = infer_surface_group(edge_data)
    hw = _safe_str(edge_data.get("highway"))
    lit = _safe_str(edge_data.get("lit"))
    landuse = _safe_str(edge_data.get("landuse"))
    leisure = _safe_str(edge_data.get("leisure"))
    name = _safe_str(edge_data.get("name"))

    has_greenery = 1.0 if (
        landuse in {"forest", "meadow", "grass", "recreation_ground", "village_green"}
        or leisure in {"park", "nature_reserve", "garden", "pitch"}
    ) else 0.0

    return {
        "length_m": length,
        "length_km": length_km,
        "abs_grade": abs_grade,
        "max_grade_abs": abs_grade,
        "uphill_m": uphill_m,
        "downhill_m": downhill_m,
        "is_paved": 1.0 if surf_group == "paved" else 0.0,
        "is_unpaved": 1.0 if surf_group == "unpaved" else 0.0,
        "is_unknown_surface": 1.0 if surf_group == "unknown" else 0.0,
        "is_trail_or_path": 1.0 if hw in TRAIL_HIGHWAYS else 0.0,
        "is_quiet_street": 1.0 if hw in QUIET_HIGHWAYS else 0.0,
        "is_busy_road": 1.0 if hw in BUSY_ROAD_HIGHWAYS else 0.0,
        "is_lit": 1.0 if lit == "yes" else 0.0,
        "has_greenery_tag": has_greenery,
        "has_name": 1.0 if name is not None else 0.0,
    }


def vectorize_route_edges(
    edge_dicts: list[dict],
    target_distance_m: float | None = None,
) -> tuple[np.ndarray, dict[str, float]]:
    """Agreguje listę krawędzi trasy do stałego wektora cech (np.ndarray)."""
    if not edge_dicts:
        vec = np.zeros(len(FEATURE_NAMES), dtype=np.float32)
        return vec, dict(zip(FEATURE_NAMES, vec.tolist()))

    edge_feats = [featurize_edge(d) for d in edge_dicts]
    total_len_m = sum(f["length_m"] for f in edge_feats)
    total_len_km = max(total_len_m / 1000.0, 1e-6)

    def weighted_mean(key: str) -> float:
        if total_len_m <= 1e-6:
            return 0.0
        num = sum(f[key] * f["length_m"] for f in edge_feats)
        return float(num / total_len_m)

    total_uphill = sum(f["uphill_m"] for f in edge_feats)
    total_downhill = sum(f["downhill_m"] for f in edge_feats)
    max_grade_abs = max(f["max_grade_abs"] for f in edge_feats)

    share_paved = weighted_mean("is_paved")
    share_unpaved = weighted_mean("is_unpaved")
    share_unknown_surf = weighted_mean("is_unknown_surface")
    share_trail = weighted_mean("is_trail_or_path")
    share_quiet = weighted_mean("is_quiet_street")
    share_busy = weighted_mean("is_busy_road")
    share_lit = weighted_mean("is_lit")
    share_greenery = weighted_mean("has_greenery_tag")
    share_named = weighted_mean("has_name")

    uphill_per_km = float(total_uphill / total_len_km)
    downhill_per_km = float(total_downhill / total_len_km)
    abs_grade_mean = weighted_mean("abs_grade")

    entropy = _shannon_entropy([share_paved, share_unpaved, share_unknown_surf])

    if target_distance_m and target_distance_m > 0:
        dist_error_rel = float(abs(total_len_m - target_distance_m) / target_distance_m)
    else:
        dist_error_rel = 0.0

    values = [
        float(total_len_m / 1000.0),
        abs_grade_mean,
        uphill_per_km,
        downhill_per_km,
        float(max_grade_abs),
        share_paved,
        share_unpaved,
        share_unknown_surf,
        share_trail,
        share_quiet,
        share_busy,
        share_lit,
        share_greenery,
        share_named,
        entropy,
        dist_error_rel,
    ]
    vec = np.array(values, dtype=np.float32)
    return vec, dict(zip(FEATURE_NAMES, [float(v) for v in vec]))


def pick_best_edge_dict(graph: nx.MultiDiGraph, u: int, v: int) -> dict | None:
    """Dla pary (u, v) w MultiDiGraph wybiera krawędź o najmniejszej długości."""
    edge_bundle = graph.get_edge_data(u, v)
    if not edge_bundle:
        return None
    best_data = None
    best_len = float("inf")
    for _, data in edge_bundle.items():
        length = float(data.get("length") or 0.0)
        if length < best_len:
            best_len = length
            best_data = data
    return best_data


def build_sample_route_edges(graph: nx.MultiDiGraph, start_node: int, target_km: float = 3.0) -> list[dict]:
    """Buduje prostą trasę testową z najkrótszych ścieżek do najdalszych osiągalnych węzłów."""
    lengths = nx.single_source_dijkstra_path_length(graph, start_node, weight="length")
    if len(lengths) < 2:
        return []

    target_m = target_km * 1000.0
    # Szukamy węzła najbardziej zbliżonego do połowy dystansu (dla pętli w tą i z powrotem)
    half_target = target_m / 2.0
    far_node = min(
        (n for n in lengths if n != start_node),
        key=lambda n: abs(lengths[n] - half_target),
    )

    try:
        path_out = nx.shortest_path(graph, start_node, far_node, weight="length")
        path_back = nx.shortest_path(graph, far_node, start_node, weight="length")
    except nx.NetworkXNoPath:
        return []

    full_nodes = path_out[:-1] + path_back
    edges: list[dict] = []
    for u, v in zip(full_nodes[:-1], full_nodes[1:]):
        d = pick_best_edge_dict(graph, u, v)
        if d is not None:
            edges.append(d)
    return edges


def print_coverage_and_stats(graph: nx.MultiDiGraph, center_node_id: int) -> None:
    num_nodes = len(graph.nodes)
    num_edges = len(graph.edges)

    print("\n" + "=" * 68)
    print("📊 REALNE POKRYCIE ATRYBUTÓW W GRAFIE")
    print("=" * 68)
    print(f"Węzły: {num_nodes} | Krawędzie kierunkowe: {num_edges}")

    elev_nodes = sum(1 for _, d in graph.nodes(data=True) if d.get("elevation") is not None)
    print(f"Pokrycie 'elevation' na węzłach: {elev_nodes}/{num_nodes} ({elev_nodes / max(num_nodes, 1) * 100:.1f}%)")

    tag_keys = ["length", "grade", "elevation_change", "surface", "highway", "lit", "landuse", "leisure", "name"]
    print("\nPokrycie tagów/atrybutów na krawędziach:")
    for key in tag_keys:
        present = sum(1 for _, _, d in graph.edges(data=True) if _safe_str(d.get(key)) is not None or (
            key in {"length", "grade", "elevation_change"} and d.get(key) is not None
        ))
        pct = present / max(num_edges, 1) * 100.0
        print(f"  - {key:<18}: {present:>6}/{num_edges:<6} ({pct:5.1f}%)")

    lengths = [float(d.get("length") or 0.0) for _, _, d in graph.edges(data=True)]
    grades_pct = [
        float(d.get("grade") or 0.0) * 100.0
        for _, _, d in graph.edges(data=True)
        if d.get("grade") is not None
    ]
    print(f"\nŁączna długość krawędzi w grafie: {sum(lengths) / 1000.0:.2f} km")
    if grades_pct:
        print(f"Nachylenie (grade): min={min(grades_pct):+.1f}%, max={max(grades_pct):+.1f}%, |mean|={np.mean(np.abs(grades_pct)):.2f}%")

    # Rozkład grup nawierzchni (po uwzględnieniu fallbacków)
    surf_groups = Counter(infer_surface_group(d) for _, _, d in graph.edges(data=True))
    print("\nGrupy nawierzchni po fallbacku (z uwzględnieniem 'unknown'):")
    for grp, cnt in surf_groups.most_common():
        print(f"  - {grp:<16}: {cnt:>6} ({cnt / max(num_edges, 1) * 100:5.1f}%)")

    print("\nKrawędzie wychodzące z najbliższego węzła:", center_node_id)
    for _, target, d in graph.out_edges(center_node_id, data=True):
        print(
            f"  -> {target} | {d.get('name') or 'bez nazwy'} | hw={d.get('highway')} | "
            f"surf={d.get('surface')} (grp={infer_surface_group(d)}) | "
            f"len={float(d.get('length') or 0.0):.1f}m | grade={float(d.get('grade') or 0.0) * 100:+.1f}%"
        )


def build_elevation_map(graph: nx.MultiDiGraph, center: GeoPoint, output_html: str) -> None:
    elevs = [float(d["elevation"]) for _, d in graph.nodes(data=True) if d.get("elevation") is not None]
    min_e = min(elevs) if elevs else 0.0
    max_e = max(elevs) if elevs else 1.0
    if min_e == max_e:
        max_e += 1.0

    colormap = cm.LinearColormap(
        colors=["#2b83ba", "#abdda4", "#ffffbf", "#fdae61", "#d7191c"],
        vmin=min_e,
        vmax=max_e,
        caption="Wysokość n.p.m. [m]",
    )

    m = folium.Map(location=[center.latitude, center.longitude], zoom_start=14, tiles="CartoDB positron")

    for u, v, d in graph.edges(data=True):
        u_e = float(graph.nodes[u].get("elevation") or min_e)
        v_e = float(graph.nodes[v].get("elevation") or min_e)
        avg_e = (u_e + v_e) / 2.0

        if "geometry" in d and isinstance(d["geometry"], LineString):
            coords = [(lat, lon) for lon, lat in d["geometry"].coords]
        else:
            coords = [
                (graph.nodes[u]["y"], graph.nodes[u]["x"]),
                (graph.nodes[v]["y"], graph.nodes[v]["x"]),
            ]

        tooltip = "<br>".join([
            f"<b>{d.get('name') or 'Odcinek bez nazwy'}</b>",
            f"highway: {d.get('highway') or '-'}",
            f"surface: {d.get('surface') or '-'} ({infer_surface_group(d)})",
            f"landuse / leisure: {d.get('landuse') or '-'} / {d.get('leisure') or '-'}",
            f"długość: {float(d.get('length') or 0.0):.1f} m",
            f"nachylenie: {float(d.get('grade') or 0.0) * 100:+.1f}%",
        ])

        folium.PolyLine(
            locations=coords,
            color=colormap(avg_e),
            weight=3.0,
            opacity=0.85,
            tooltip=tooltip,
        ).add_to(m)

    folium.Marker(
        [center.latitude, center.longitude],
        popup="Punkt testowy",
        icon=folium.Icon(color="red", icon="flag"),
    ).add_to(m)
    colormap.add_to(m)
    m.save(output_html)
    print(f"\n🗺️ Zapisano mapę: {os.path.abspath(output_html)}")


def main() -> None:
    center = GeoPoint(latitude=50.45, longitude=23.435)
    radius_meters = 4000.0
    target_km = 4.0

    print(f"Budowanie grafu dla ({center.latitude}, {center.longitude}), promień={radius_meters} m...")
    graph = GraphBuilder.build_graph(center, radius_meters)
    if graph is None or len(graph.nodes) == 0:
        print("❌ Graf pusty lub błąd budowania.")
        return

    center_node_id = ox.distance.nearest_nodes(graph, X=center.longitude, Y=center.latitude)
    print_coverage_and_stats(graph, center_node_id)

    route_edges = build_sample_route_edges(graph, center_node_id, target_km=target_km)
    vec, feat_map = vectorize_route_edges(route_edges, target_distance_m=target_km * 1000.0)

    print("\n" + "=" * 68)
    print(f"🧬 WEKTOR CECH PRZYKŁADOWEJ TRASY ({len(route_edges)} krawędzi, kształt={vec.shape})")
    print("=" * 68)
    for name, val in feat_map.items():
        print(f"  - {name:<28}: {val:.4f}")
    print("\nSurowy wektor np.ndarray:")
    print(np.round(vec, 4))

    build_elevation_map(graph, center, "output_elevation_map.html")


if __name__ == "__main__":
    main()