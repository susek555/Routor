from dataclasses import dataclass

from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.data.route_attributes import RouteAttributes


@dataclass
class GeneratedRouteVariant:
    variant_index: int
    route_nodes: list[int]
    original_node_path: list[int]
    reconstructed_points: list[GeoPoint]
    actual_distance_m: float
    fitness_score: float
    attributes: RouteAttributes
