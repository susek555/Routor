import csv
import logging
import math
import os
import time
from dataclasses import dataclass

import folium
from folium import LayerControl
from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator
from src.generate_routes.algorithm.evaluator_params import BoundingBoxEnum, EvaluatorParams
from src.generate_routes.algorithm.route_variant_generator import (
    GraphPipelineContext,
    RouteVariantGenerator,
    RouteVariantGeneratorParams,
)
from src.generate_routes.algorithm.snapper import Snapper
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.data.route_attributes import FEATURE_NAMES, RouteAttributes
from src.generate_routes.graph_builder.graph_builder import GraphBuilder
from src.generate_routes.graph_builder.graph_converter import GraphConverter
from src.generate_routes.preferences.vectorizer import Vectorizer
from src.generate_routes.preferences.vectorizer_params import VectorizerParams

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

ESRI_SATELLITE = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
ESRI_ATTR = "Esri World Imagery"
ROUTE_PALETTE = [
    "#00E5FF",
    "#FF0055",
    "#76FF03",
    "#FFD600",
    "#D500F9",
    "#FF6D00",
    "#00B0FF",
    "#64DD17",
    "#FF1744",
    "#AA00FF",
]

DISTANCES_METERS = [2000.0, 5000.0, 10000.0, 20000.0]
VARIANTS_PER_RUN = 10
MIN_FITNESS = 0.5
OUTPUT_CSV_PATH = "route_feature_vectors.csv"
OUTPUT_HTML_PATH = "best_routes_by_location_and_distance.html"


@dataclass(frozen=True)
class StartLocation:
    name: str
    terrain_type: str
    point: GeoPoint
    graph_radius_meters: float = 12000.0


START_LOCATIONS: list[StartLocation] = [
    StartLocation(
        name="zakopane",
        terrain_type="mountain_town_big_elevation",
        point=GeoPoint(latitude=49.284856, longitude=19.967932),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="nowy_targ",
        terrain_type="hilly_dense",
        point=GeoPoint(latitude=49.4778, longitude=20.0323),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="bukowiec_bieszczady_sparse",
        terrain_type="hilly_sparse",
        point=GeoPoint(latitude=49.311159, longitude=22.410596),
        graph_radius_meters=14000.0,
    ),
    StartLocation(
        name="mountain_village",
        terrain_type="mountain_village",
        point=GeoPoint(latitude=49.799855, longitude=20.245967),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="przemysl",
        terrain_type="hilly_town_dense",
        point=GeoPoint(latitude=49.7850, longitude=22.7673),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="krakow",
        terrain_type="hilly_city_dense",
        point=GeoPoint(latitude=50.0647, longitude=19.9450),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="warszawa",
        terrain_type="plain_dense",
        point=GeoPoint(latitude=52.2297, longitude=21.0118),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="flat_village",
        terrain_type="flat_village",
        point=GeoPoint(latitude=52.429263, longitude=19.461860),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="plain_sparse",
        terrain_type="plain_sparse",
        point=GeoPoint(latitude=51.932360, longitude=20.741163),
        graph_radius_meters=14000.0,
    ),
    StartLocation(
        name="plain_rural_alt",
        terrain_type="plain_rural_alt",
        point=GeoPoint(latitude=50.448071, longitude=23.416476),
        graph_radius_meters=14000.0,
    ),
    StartLocation(
        name="park_slaski_trails",
        terrain_type="urban_park_trail",
        point=GeoPoint(latitude=50.2738, longitude=18.9833),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="szklarska_poreba_steep",
        terrain_type="mountain_ridge_steep",
        point=GeoPoint(latitude=50.8165, longitude=15.5240),
        graph_radius_meters=14000.0,
    ),
    StartLocation(
        name="kampinos_forest_edge",
        terrain_type="forest_edge_trails",
        point=GeoPoint(latitude=52.2995, longitude=20.7350),
        graph_radius_meters=14000.0,
    ),
    StartLocation(
        name="wroclaw_odra_corridor",
        terrain_type="river_promenade",
        point=GeoPoint(latitude=51.1135, longitude=17.0365),
        graph_radius_meters=12000.0,
    ),
    StartLocation(
        name="mikolajki_rolling",
        terrain_type="lake_rolling_hills",
        point=GeoPoint(latitude=53.8035, longitude=21.5715),
        graph_radius_meters=14000.0,
    ),
]


def _checkpoint_radius_for_distance(target_distance_m: float, max_radius_m: float) -> float:
    return min(max(1500.0, target_distance_m * 0.4), max_radius_m * 0.85)


def _log_graph_density(loc: StartLocation, graph) -> None:
    area_km2 = max(math.pi * (loc.graph_radius_meters / 1000.0) ** 2, 1e-6)
    num_edges = graph.number_of_edges()
    num_nodes = graph.number_of_nodes()
    edges_per_km2 = num_edges / area_km2
    mean_deg = (2.0 * num_edges / num_nodes) if num_nodes > 0 else 0.0
    logger.info(
        "Statystyki grafu [%s | %s]: nodes=%d, edges=%d, edges/km2=%.2f, avg_deg=%.2f",
        loc.name,
        loc.terrain_type,
        num_nodes,
        num_edges,
        edges_per_km2,
        mean_deg,
    )


def _create_base_map(center: GeoPoint, zoom: int = 12) -> folium.Map:
    m = folium.Map(location=[center.latitude, center.longitude], zoom_start=zoom, tiles=None)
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


def _build_popup_html(best_item: dict) -> str:
    attrs: RouteAttributes = best_item["attributes"]
    raw = attrs.raw
    target_d = best_item["target_distance_m"]
    actual_d = best_item["actual_distance_m"]
    diff_m = actual_d - target_d
    sign = "+" if diff_m >= 0 else ""
    return (
        f"<b>{best_item['location_name']}</b> ({best_item['terrain_type']})<br>"
        f"Cel: {target_d / 1000.0:.1f} km | Długość: {actual_d / 1000.0:.2f} km ({sign}{diff_m:.0f} m)<br>"
        f"Wariant: #{best_item['variant_idx']} | Fitness: <b>{best_item['fitness']:.4f}</b><br>"
        f"Ścieżki/trasy: {raw.get('share_path_track', 0.0):.2f} | "
        f"Przewyższenia/km: {raw.get('elevation_gain_per_km', 0.0):.1f} m/km | "
        f"Skręty/km: {raw.get('turn_rad_per_km', 0.0):.2f}"
    )


def save_best_routes_map(
    best_routes: list[dict],
    fallback_center: GeoPoint,
    output_html: str,
) -> None:
    if not best_routes:
        logger.warning("Brak najlepszych tras spełniających kryteria do zapisania w HTML.")
        return

    first_pts = best_routes[0]["coords"]
    map_center = first_pts[0] if first_pts else (fallback_center.latitude, fallback_center.longitude)
    m = _create_base_map(GeoPoint(latitude=map_center[0], longitude=map_center[1]), zoom=11)

    for idx, item in enumerate(best_routes):
        coords: list[tuple[float, float]] = item["coords"]
        if not coords:
            continue

        color = ROUTE_PALETTE[idx % len(ROUTE_PALETTE)]
        target_km = item["target_distance_m"] / 1000.0
        actual_km = item["actual_distance_m"] / 1000.0
        layer_name = f"{item['location_name']} | {target_km:.0f}km (fit={item['fitness']:.3f}, {actual_km:.2f}km)"
        group = folium.FeatureGroup(name=layer_name, show=(idx < 5))
        popup_html = _build_popup_html(item)

        folium.PolyLine(
            locations=coords,
            color=color,
            weight=4,
            opacity=0.85,
            tooltip=layer_name,
            popup=folium.Popup(popup_html, max_width=320),
        ).add_to(group)

        folium.Marker(
            location=list(coords[0]),
            icon=folium.Icon(color="green", icon="play"),
            popup=folium.Popup(popup_html, max_width=320),
            tooltip=f"Start: {layer_name}",
        ).add_to(group)

        group.add_to(m)

    LayerControl(collapsed=False).add_to(m)
    os.makedirs(os.path.dirname(os.path.abspath(output_html)), exist_ok=True)
    m.save(output_html)
    logger.info("Mapa najlepszych wariantów zapisana do: %s", os.path.abspath(output_html))


def collect_feature_vectors_and_best_html(
    locations: list[StartLocation],
    distances_m: list[float],
    variants_per_run: int,
    min_fitness: float,
    output_csv: str,
    output_html: str,
) -> None:
    dist_calc = AreaDistanceCalculator.get_instance()
    vectorizer = Vectorizer(params=VectorizerParams(), calc=dist_calc)

    evaluator_params = EvaluatorParams(
        distance_penalty_weight=2.0,
        overlap_penalty_weight=5.0,
        bounding_box=BoundingBoxEnum.M_80.value,
    )

    meta_columns = [
        "location_name",
        "terrain_type",
        "target_distance_m",
        "actual_distance_m",
        "variant_idx",
        "fitness",
    ]
    fieldnames = meta_columns + list(FEATURE_NAMES)

    os.makedirs(os.path.dirname(os.path.abspath(output_csv)), exist_ok=True)
    saved_count = 0
    rejected_count = 0
    best_by_pair: dict[tuple[str, float], dict] = {}

    with open(output_csv, mode="w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()

        for loc in locations:
            logger.info("Budowanie grafu dla punktu '%s' (%s)...", loc.name, loc.terrain_type)
            dist_calc.reset()
            dist_calc.configure(ref_lat=loc.point.latitude)

            try:
                raw_graph = GraphBuilder.build_graph(loc.point, loc.graph_radius_meters)
                if raw_graph is None or len(raw_graph.nodes) == 0:
                    logger.warning("Pusty graf dla punktu '%s' — pomijam.", loc.name)
                    continue

                _log_graph_density(loc, raw_graph)

                converter = GraphConverter(original_map=raw_graph)
                simple_graph = converter.convert_graph_to_algorithm()
                snapper = Snapper(raw_map=simple_graph)
                _, snapped_center = snapper.snap_point(loc.point)

                graph_ctx = GraphPipelineContext(
                    raw_graph=raw_graph,
                    simple_graph=simple_graph,
                    converter=converter,
                    snapper=snapper,
                )

                for target_dist_m in distances_m:
                    cp_radius = _checkpoint_radius_for_distance(target_dist_m, loc.graph_radius_meters)
                    pair_key = (loc.name, float(target_dist_m))

                    generator_params = RouteVariantGeneratorParams(
                        vns_params=VNSParams(target_distance=target_dist_m),
                        evaluator_params=evaluator_params,
                    )
                    variant_generator = RouteVariantGenerator(
                        graph_ctx=graph_ctx,
                        vectorizer=vectorizer,
                        params=generator_params,
                    )

                    for variant_idx in range(1, variants_per_run + 1):
                        t0 = time.perf_counter()
                        variant = variant_generator.generate(
                            variant_index=variant_idx,
                            center=snapped_center,
                            checkpoint_radius_m=cp_radius,
                            target_distance_m=target_dist_m,
                        )
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0

                        if variant is None or variant.fitness_score < min_fitness:
                            rejected_count += 1
                            fit_str = f"{variant.fitness_score:.4f}" if variant is not None else "None"
                            logger.info(
                                "[%s | %.0fm | #%d] Odrzucono (fitness=%s < %.2f, %.1f ms)",
                                loc.name,
                                target_dist_m,
                                variant_idx,
                                fit_str,
                                min_fitness,
                                elapsed_ms,
                            )
                            continue

                        attrs = variant.attributes
                        row: dict[str, object] = {
                            "location_name": loc.name,
                            "terrain_type": loc.terrain_type,
                            "target_distance_m": float(target_dist_m),
                            "actual_distance_m": float(variant.actual_distance_m),
                            "variant_idx": int(variant_idx),
                            "fitness": float(variant.fitness_score),
                        }
                        for feat_name in FEATURE_NAMES:
                            val = attrs.raw.get(feat_name, getattr(attrs, feat_name))
                            row[feat_name] = float(val)

                        writer.writerow(row)
                        saved_count += 1

                        current_best = best_by_pair.get(pair_key)
                        if current_best is None or variant.fitness_score > current_best["fitness"]:
                            best_by_pair[pair_key] = {
                                "location_name": loc.name,
                                "terrain_type": loc.terrain_type,
                                "target_distance_m": float(target_dist_m),
                                "actual_distance_m": float(variant.actual_distance_m),
                                "variant_idx": int(variant_idx),
                                "fitness": float(variant.fitness_score),
                                "attributes": attrs,
                                "coords": [(p.latitude, p.longitude) for p in variant.reconstructed_points],
                            }

                        logger.info(
                            "[%s | %.0fm | #%d] Zapisano (fitness=%.4f, len=%.1fm, %.1f ms)",
                            loc.name,
                            target_dist_m,
                            variant_idx,
                            variant.fitness_score,
                            variant.actual_distance_m,
                            elapsed_ms,
                        )
            finally:
                dist_calc.reset()

    save_best_routes_map(
        best_routes=list(best_by_pair.values()),
        fallback_center=locations[0].point if locations else GeoPoint(latitude=52.2297, longitude=21.0118),
        output_html=output_html,
    )

    logger.info(
        "Gotowe. Zapisano %d wektorów do '%s' (odrzucono %d) oraz %d najlepszych tras do '%s'.",
        saved_count,
        os.path.abspath(output_csv),
        rejected_count,
        len(best_by_pair),
        os.path.abspath(output_html),
    )


if __name__ == "__main__":
    collect_feature_vectors_and_best_html(
        locations=START_LOCATIONS,
        distances_m=DISTANCES_METERS,
        variants_per_run=VARIANTS_PER_RUN,
        min_fitness=MIN_FITNESS,
        output_csv=OUTPUT_CSV_PATH,
        output_html=OUTPUT_HTML_PATH,
    )
