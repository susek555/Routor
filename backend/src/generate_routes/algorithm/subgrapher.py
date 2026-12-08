import math
from dataclasses import dataclass

import networkx as nx
import numpy as np

from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.data.map import Map

# Buffer radius around checkpoint endpoints to ensure multiple entry/exit streets
CHECKPOINT_BUFFER_RADIUS_METERS = 500.0

# Lateral slack bounds for elliptical stage corridor
BASE_LATERAL_SLACK_METERS = 500.0
MAX_LATERAL_SLACK_METERS = 1000.0
SLACK_FOCAL_GROWTH_FACTOR = 0.20

# Expected checkpoint count for standard 4-stage loop partitioning
EXPECTED_CHECKPOINT_COUNT = 4


@dataclass(frozen=True)
class _CorridorSpec:
    """Defines a directed checkpoint corridor and its lateral slack bounds."""

    start_point: GeoPoint
    end_point: GeoPoint
    base_slack: float
    max_slack: float


class Subgrapher:
    """Extracts, buffers, and prunes stage subgraphs along sequential checkpoint corridors."""

    @classmethod
    def _extract_corridor_nodes(
        cls,
        graph: Map,
        calc: AreaDistanceCalculator,
        corridor: _CorridorSpec,
    ) -> set[int]:
        """Extracts node IDs situated within the corridor ellipse and checkpoint radial buffers."""
        start_x = corridor.start_point.longitude * calc.lon_scale
        start_y = corridor.start_point.latitude * calc.lat_scale
        end_x = corridor.end_point.longitude * calc.lon_scale
        end_y = corridor.end_point.latitude * calc.lat_scale

        focal_dist = math.hypot(end_x - start_x, end_y - start_y)
        c = focal_dist / 2.0

        semi_minor_b = min(corridor.base_slack + SLACK_FOCAL_GROWTH_FACTOR * focal_dist, corridor.max_slack)
        semi_major_a = math.hypot(c, semi_minor_b)
        max_perimeter = 2.0 * semi_major_a

        node_ids: list[int] = []
        coords_latlon: list[tuple[float, float]] = []

        for node_id, node_attrs in graph.nodes(data=True):
            lat = node_attrs.get("y", node_attrs.get("lat"))
            lon = node_attrs.get("x", node_attrs.get("lon"))
            if lat is None or lon is None:
                continue
            node_ids.append(node_id)
            coords_latlon.append((float(lat), float(lon)))

        if not node_ids:
            return set()

        xy = calc.to_xy_array(coords_latlon)
        dx_start = xy[:, 0] - start_x
        dy_start = xy[:, 1] - start_y
        dist_start = np.hypot(dx_start, dy_start)

        dx_end = xy[:, 0] - end_x
        dy_end = xy[:, 1] - end_y
        dist_end = np.hypot(dx_end, dy_end)

        in_buffer = (dist_start <= CHECKPOINT_BUFFER_RADIUS_METERS) | (dist_end <= CHECKPOINT_BUFFER_RADIUS_METERS)
        in_ellipse = (dist_start + dist_end) <= max_perimeter
        selected_mask = in_buffer | in_ellipse

        return {node_ids[idx] for idx in np.flatnonzero(selected_mask)}

    @staticmethod
    def _prune_dead_ends(graph: nx.Graph, protected_nodes: set[int]) -> nx.Graph:
        """Iteratively removes dead-end nodes (degree <= 1), preserving protected route nodes."""
        pruned_graph = graph.copy()

        while True:
            dead_ends = [
                node for node in pruned_graph.nodes if node not in protected_nodes and pruned_graph.degree(node) <= 1
            ]
            if not dead_ends:
                break
            pruned_graph.remove_nodes_from(dead_ends)

        return pruned_graph

    @classmethod
    def _ensure_connected_nodes(
        cls,
        graph: Map,
        stage_nodes: set[int],
        source: int,
        target: int,
    ) -> set[int]:
        """Guarantees at least one traversable path between source and target."""
        stage_nodes.update((source, target))
        if not nx.has_path(graph.subgraph(stage_nodes), source, target):
            try:
                fallback_path = nx.shortest_path(graph, source=source, target=target, weight="length")
                stage_nodes.update(fallback_path)
            except nx.NetworkXNoPath:
                pass
        return stage_nodes

    @classmethod
    def _build_stage_subgraph(
        cls,
        map_graph: Map,
        stage_nodes: set[int],
        source_node: int | None,
        target_node: int | None,
    ) -> Map:
        """Builds, connects, and prunes dead ends for a single stage corridor."""
        if source_node is None or target_node is None:
            return map_graph.subgraph(stage_nodes).copy()

        connected_nodes = cls._ensure_connected_nodes(map_graph, stage_nodes, source_node, target_node)
        subgraph: Map = map_graph.subgraph(connected_nodes).copy()

        if nx.has_path(subgraph, source_node, target_node):
            try:
                baseline_path = nx.shortest_path(subgraph, source=source_node, target=target_node, weight="length")
                protected = set(baseline_path)
            except nx.NetworkXNoPath:
                protected = {source_node, target_node}
            return cls._prune_dead_ends(subgraph, protected_nodes=protected)

        return subgraph

    @classmethod
    def extract_subgraphs(
        cls,
        map_graph: Map,
        checkpoints: list[GeoPoint],
        checkpoint_node_ids: list[int] | None = None,
        base_lateral_slack: float = BASE_LATERAL_SLACK_METERS,
        max_lateral_slack: float = MAX_LATERAL_SLACK_METERS,
    ) -> list[Map]:
        """Slices map into sequential stage subgraphs with elliptical corridors and node buffers."""
        if len(checkpoints) != EXPECTED_CHECKPOINT_COUNT:
            return [map_graph.copy()]

        calc = AreaDistanceCalculator.get_instance()
        pts = list(checkpoints) + [checkpoints[0]]
        nodes = list(checkpoint_node_ids) + [checkpoint_node_ids[0]] if checkpoint_node_ids else None

        stage_subgraphs: list[Map] = []
        for i in range(len(pts) - 1):
            corridor = _CorridorSpec(
                start_point=pts[i],
                end_point=pts[i + 1],
                base_slack=base_lateral_slack,
                max_slack=max_lateral_slack,
            )
            stage_nodes = cls._extract_corridor_nodes(
                graph=map_graph,
                calc=calc,
                corridor=corridor,
            )

            src = nodes[i] if nodes else None
            tgt = nodes[i + 1] if nodes else None

            stage_subgraphs.append(cls._build_stage_subgraph(map_graph, stage_nodes, src, tgt))

        return stage_subgraphs
