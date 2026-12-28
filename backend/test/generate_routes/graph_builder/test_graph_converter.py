from unittest.mock import MagicMock, patch

import networkx as nx
import pytest
from shapely.geometry import LineString
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.graph_builder.graph_converter import GraphConverter


@pytest.fixture
def empty_map():
    return nx.MultiDiGraph()


@pytest.fixture
def linear_corridor_map():
    """Builds a linear directed chain: 1 -> 2 -> 3 -> 4, where nodes 2 and 3 have degree 2."""
    graph = nx.MultiDiGraph()
    graph.add_node(1, x=21.0, y=52.0)
    graph.add_node(2, x=21.1, y=52.1)
    graph.add_node(3, x=21.2, y=52.2)
    graph.add_node(4, x=21.3, y=52.3)

    graph.add_edge(1, 2, key=0, length=100.0)
    graph.add_edge(2, 3, key=0, length=100.0)
    graph.add_edge(3, 4, key=0, length=100.0)
    return graph


@pytest.fixture
def dead_end_map():
    """Builds a T-junction graph where node 2 is a 3-way junction with a short stub at node 1."""
    graph = nx.MultiDiGraph()
    for n, (lon, lat) in enumerate([(21.0, 52.0), (21.1, 52.1), (21.2, 52.2), (21.3, 52.3)], start=1):
        graph.add_node(n, x=lon, y=lat)

    # 1 <-> 2: short dead-end stub (length 30.0)
    graph.add_edge(1, 2, key=0, length=30.0)
    graph.add_edge(2, 1, key=0, length=30.0)

    # 3 <-> 2 <-> 4: main corridor through junction 2
    graph.add_edge(3, 2, key=0, length=200.0)
    graph.add_edge(2, 3, key=0, length=200.0)
    graph.add_edge(2, 4, key=0, length=200.0)
    graph.add_edge(4, 2, key=0, length=200.0)
    return graph


class TestGraphConverterExecutionFlow:
    @patch.object(GraphConverter, "_keep_largest_component")
    @patch.object(GraphConverter, "_prune_dead_ends")
    @patch.object(GraphConverter, "_contract_degree_two")
    def test_convert_graph_to_algorithm_execution_flow(
        self,
        mock_contract,
        mock_prune,
        mock_keep_largest,
        empty_map,
    ):
        """Verifies simplification pipeline sequence and private edge pruning."""
        empty_map.add_node(1, x=21.0, y=52.0)
        empty_map.add_node(2, x=21.1, y=52.1)
        empty_map.add_node(3, x=21.2, y=52.2)
        empty_map.add_edge(1, 2, key=0, service="driveway")
        empty_map.add_edge(2, 3, key=0, service="highway")

        contracted_mock = MagicMock()
        mock_contract.return_value = contracted_mock
        largest_comp_mock = MagicMock()
        mock_keep_largest.return_value = largest_comp_mock

        converter = GraphConverter(original_map=empty_map)
        protected_nodes = {1}
        result = converter.convert_graph_to_algorithm(protected_nodes=protected_nodes)

        # Step 1: Ensure private edges are stripped before passing to contraction
        mock_contract.assert_called_once()
        passed_graph = mock_contract.call_args[0][0]
        assert not passed_graph.has_edge(1, 2)
        assert passed_graph.has_edge(2, 3)

        # Step 2: Contract degree-2 corridors
        assert mock_contract.call_args[0][1] == protected_nodes

        # Step 3: Prune dead-end stubs
        mock_prune.assert_called_once_with(
            contracted_mock,
            converter.MIN_DEAD_END_LENGTH_METERS,
            protected_nodes,
        )

        # Step 4: Retain the largest connected component
        mock_keep_largest.assert_called_once_with(contracted_mock)
        assert result == largest_comp_mock
        assert converter.simplified_map == largest_comp_mock


class TestGraphConverterIntegration:
    def test_corridor_contraction_creates_macro_edge(self, linear_corridor_map):
        """Verifies that intermediate degree-2 nodes are collapsed into a single macro-edge."""
        converter = GraphConverter(original_map=linear_corridor_map)
        simplified = converter.convert_graph_to_algorithm()

        assert set(simplified.nodes) == {1, 4}
        assert simplified.has_edge(1, 4)

        macro_edge = simplified.get_edge_data(1, 4)[0]
        assert macro_edge["length"] == 300.0
        assert macro_edge["path_nodes"] == [1, 2, 3, 4]

    def test_protected_nodes_prevent_contraction(self, linear_corridor_map):
        """Protected nodes must remain intact regardless of their topological degree."""
        converter = GraphConverter(original_map=linear_corridor_map)
        simplified = converter.convert_graph_to_algorithm(protected_nodes={2})

        assert 2 in simplified.nodes
        assert simplified.has_edge(1, 2)
        assert simplified.has_edge(2, 4)

    def test_private_and_service_edges_filtering(self, empty_map):
        """Ensures access and service attributes filter out restricted road segments."""
        empty_map.add_node(1, x=21.0, y=52.0)
        empty_map.add_node(2, x=21.1, y=52.1)
        empty_map.add_node(3, x=21.2, y=52.2)

        empty_map.add_edge(1, 2, key=0, access="private", length=100.0)
        empty_map.add_edge(1, 2, key=1, access=["permissive", "private"], length=100.0)
        empty_map.add_edge(1, 2, key=2, service="parking_aisle", length=100.0)
        empty_map.add_edge(1, 2, key=3, service="driveway", length=100.0)
        empty_map.add_edge(1, 2, key=4, access="public", length=100.0)

        empty_map.add_edge(2, 3, key=0, access="public", length=100.0)
        empty_map.add_edge(3, 1, key=0, access="public", length=100.0)

        converter = GraphConverter(original_map=empty_map)
        simplified = converter.convert_graph_to_algorithm(protected_nodes={1, 2, 3})

        remaining_edges_1_2 = simplified.get_edge_data(1, 2) or {}
        assert len(remaining_edges_1_2) == 1

        surviving_edge_attrs = next(iter(remaining_edges_1_2.values()))
        assert surviving_edge_attrs["length"] == 100.0
        assert surviving_edge_attrs["path_nodes"] == [1, 2]

    def test_prune_dead_ends_respects_threshold_and_protection(self, dead_end_map):
        """Dead ends under the length threshold are pruned unless explicitly protected."""
        graph_to_prune = dead_end_map.copy()
        GraphConverter._prune_dead_ends(graph_to_prune, max_dead_end_length=50.0, protected_nodes={2, 3, 4})
        assert 1 not in graph_to_prune.nodes
        assert {2, 3, 4}.issubset(graph_to_prune.nodes)

        graph_protected = dead_end_map.copy()
        GraphConverter._prune_dead_ends(graph_protected, max_dead_end_length=50.0, protected_nodes={1, 2, 3, 4})
        assert 1 in graph_protected.nodes

    def test_expand_node_path_to_original_uses_macro_edges(self, linear_corridor_map):
        """Expands contracted macro-edges back into the original node sequence."""
        converter = GraphConverter(original_map=linear_corridor_map)
        converter.convert_graph_to_algorithm()

        expanded = converter.expand_node_path_to_original([1, 4])
        assert expanded == [1, 2, 3, 4]

    def test_reconstruct_geometry_with_linestring_geometry(self, empty_map):
        """Verifies geometric reconstruction using underlying LineString data and length calculation."""
        empty_map.add_node(1, x=21.0, y=52.0)
        empty_map.add_node(2, x=21.2, y=52.2)

        curve = LineString([(21.0, 52.0), (21.1, 52.05), (21.2, 52.2)])
        empty_map.add_edge(1, 2, key=0, length=150.0, geometry=curve)

        converter = GraphConverter(original_map=empty_map)
        route, distance = converter.reconstruct_geometry_from_original_nodes([1, 2])

        assert len(route) == 3
        assert all(isinstance(pt, GeoPoint) for pt in route)
        assert (route[0].latitude, route[0].longitude) == (52.0, 21.0)
        assert (route[1].latitude, route[1].longitude) == (52.05, 21.1)
        assert (route[2].latitude, route[2].longitude) == (52.2, 21.2)
        assert distance == 150

    def test_reconstruct_geometry_fallback_to_node_coords_when_no_linestring(self, linear_corridor_map):
        """Falls back to straight node coordinates when edges lack LineString geometry."""
        converter = GraphConverter(original_map=linear_corridor_map)
        expanded = converter.expand_node_path_to_original([1, 4])
        route, distance = converter.reconstruct_geometry_from_original_nodes(expanded)

        assert len(route) == 4
        assert [pt.latitude for pt in route] == [52.0, 52.1, 52.2, 52.3]
        assert [pt.longitude for pt in route] == [21.0, 21.1, 21.2, 21.3]
        assert distance == 300

    def test_reconstruct_geometry_single_or_empty_node_path(self, empty_map):
        """Returns direct point representations and zero distance for short paths."""
        empty_map.add_node(10, x=21.01, y=52.22)
        converter = GraphConverter(original_map=empty_map)

        route, distance = converter.reconstruct_geometry_from_original_nodes([10])

        assert len(route) == 1
        assert route[0].latitude == 52.22
        assert route[0].longitude == 21.01
        assert distance == 0
