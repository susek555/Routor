from __future__ import annotations

from collections import defaultdict

import numpy as np
import osmnx as ox

from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.graph_builder.graph_builder import GraphBuilder

ox.settings.use_cache = False


def normalize_highway_value(raw_val) -> str:
    """Zamienia wartość tagu `highway` na czytelny napis (obsługuje też listy)."""
    if raw_val is None:
        return "<NONE>"
    if isinstance(raw_val, float) and np.isnan(raw_val):
        return "<NAN>"
    if isinstance(raw_val, (list, tuple, set)):
        cleaned = sorted({str(x).strip().lower() for x in raw_val if x is not None and str(x).strip()})
        return " | ".join(cleaned) if cleaned else "<EMPTY_LIST>"
    val_str = str(raw_val).strip().lower()
    return val_str if val_str else "<EMPTY>"


def inspect_highway_values(graph) -> None:
    total_edges = len(graph.edges)
    total_length_m = 0.0

    stats = defaultdict(lambda: {"edges": 0, "length_m": 0.0})

    for _, _, data in graph.edges(data=True):
        hw_key = normalize_highway_value(data.get("highway"))
        length_m = float(data.get("length") or 0.0)
        if np.isnan(length_m) or length_m < 0:
            length_m = 0.0

        stats[hw_key]["edges"] += 1
        stats[hw_key]["length_m"] += length_m
        total_length_m += length_m

    sorted_items = sorted(
        stats.items(),
        key=lambda item: item[1]["length_m"],
        reverse=True,
    )

    print("\n" + "=" * 86)
    print(f"🛣️  WARTOŚCI ATRYBUTU 'highway' (krawędzie: {total_edges}, długość: {total_length_m / 1000:.2f} km)")
    print("=" * 86)
    print(f"{'highway':<28} | {'krawędzie':>9} | {'% kraw.':>7} | {'długość [km]':>12} | {'% dł.':>6}")
    print("-" * 86)

    for hw_key, row in sorted_items:
        edges_cnt = row["edges"]
        len_km = row["length_m"] / 1000.0
        pct_edges = (edges_cnt / total_edges * 100.0) if total_edges > 0 else 0.0
        pct_len = (row["length_m"] / total_length_m * 100.0) if total_length_m > 0 else 0.0
        print(f"{hw_key:<28} | {edges_cnt:>9} | {pct_edges:>6.2f}% | {len_km:>12.2f} | {pct_len:>5.2f}%")

    print("=" * 86)
    print(f"Liczba unikalnych wartości 'highway': {len(sorted_items)}\n")


def main() -> None:
    # center = GeoPoint(latitude=50.45, longitude=23.435)

    center = GeoPoint(latitude=52.23, longitude=21.00)  # WWA
    radius_meters = 10000.0

    print(f"Budowanie grafu dla ({center.latitude}, {center.longitude}), promień={radius_meters} m...")
    graph = GraphBuilder.build_graph(center, radius_meters)

    if graph is None or len(graph.nodes) == 0:
        print("❌ Graf pusty lub nie udało się go zbudować.")
        return

    inspect_highway_values(graph)


if __name__ == "__main__":
    main()
