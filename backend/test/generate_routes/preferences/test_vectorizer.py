import math
from unittest.mock import MagicMock

import networkx as nx
import pytest

from src.generate_routes.data.route_attributes import RouteAttributes, RouteFeature
from src.generate_routes.preferences.vectorizer import Vectorizer, _StepSample
from src.generate_routes.preferences.vectorizer_params import VectorizerParams


@pytest.fixture
def vectorizer_params():
    """Creates default VectorizerParams for unit tests."""
    return VectorizerParams()


@pytest.fixture
def mock_calc():
    """Creates a mocked AreaDistanceCalculator with deterministic planar scaling."""
    calc = MagicMock()
    calc.lat_scale = 111_000.0
    calc.lon_scale = 70_000.0
    calc._ensure_configured = MagicMock()
    calc.distance.side_effect = lambda a, b: math.hypot(
        (b[0] - a[0]) * calc.lat_scale,
        (b[1] - a[1]) * calc.lon_scale,
    )
    return calc


def _build_simple_graph() -> nx.MultiDiGraph:
    """Builds a small square-like MultiDiGraph with elevations and highway tags."""
    graph = nx.MultiDiGraph()
    nodes = [
        (1, {"y": 52.200, "x": 21.000, "elevation": 100.0}),
        (2, {"y": 52.205, "x": 21.000, "elevation": 110.0}),
        (3, {"y": 52.205, "x": 21.010, "elevation": 120.0}),
        (4, {"y": 52.200, "x": 21.010, "elevation": 105.0}),
    ]
    for node_id, attrs in nodes:
        graph.add_node(node_id, **attrs)

    graph.add_edge(1, 2, key=0, length=500.0, highway="footway")
    graph.add_edge(2, 3, key=0, length=700.0, highway="residential")
    graph.add_edge(3, 4, key=0, length=500.0, highway="secondary")
    graph.add_edge(4, 1, key=0, length=700.0, highway="steps")
    return graph


def _feature_value(attrs: RouteAttributes, feature: RouteFeature) -> float:
    return float(getattr(attrs, feature.value))


class TestVectorizerGuardsAndNormalization:
    def test_returns_empty_attributes_for_short_or_empty_graph(self, vectorizer_params, mock_calc):
        """Returns empty RouteAttributes when path is too short or graph has no nodes."""
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)
        empty_graph = nx.MultiDiGraph()

        assert vec.vectorize([], _build_simple_graph()) == RouteAttributes.from_raw_dict({})
        assert vec.vectorize([1], _build_simple_graph()) == RouteAttributes.from_raw_dict({})
        assert vec.vectorize([1, 2], empty_graph) == RouteAttributes.from_raw_dict({})

    def test_normalize_delegates_to_normalizer_when_present(self, vectorizer_params, mock_calc):
        """Calls normalizer.normalize_attributes when configured, otherwise returns input."""
        raw_attrs = RouteAttributes.from_raw_dict({RouteFeature.DIST_ERR_REL.value: 0.2})
        normalized_attrs = RouteAttributes.from_raw_dict({RouteFeature.DIST_ERR_REL.value: 0.1})

        vec_without_norm = Vectorizer(params=vectorizer_params, calc=mock_calc, normalizer=None)
        assert vec_without_norm.normalize(raw_attrs) is raw_attrs

        normalizer = MagicMock()
        normalizer.normalize_attributes.return_value = normalized_attrs
        vec_with_norm = Vectorizer(params=vectorizer_params, calc=mock_calc, normalizer=normalizer)

        result = vec_with_norm.normalize(raw_attrs)
        assert result is normalized_attrs
        normalizer.normalize_attributes.assert_called_once_with(raw_attrs)


class TestVectorizerStepCollectionAndMetrics:
    def test_vectorize_computes_highway_shares_and_distance_error(self, vectorizer_params, mock_calc):
        """Computes all expected RouteFeature values for a closed loop with mixed highways."""
        graph = _build_simple_graph()
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)

        attrs = vec.vectorize([1, 2, 3, 4, 1], graph, target_distance_m=2400.0)

        assert isinstance(attrs, RouteAttributes)
        assert _feature_value(attrs, RouteFeature.DIST_ERR_REL) == pytest.approx(0.0)
        assert _feature_value(attrs, RouteFeature.SHARE_PATH_TRACK) == pytest.approx(500.0 / 2400.0)
        assert _feature_value(attrs, RouteFeature.SHARE_QUIET_STREET) == pytest.approx(700.0 / 2400.0)
        assert _feature_value(attrs, RouteFeature.SHARE_ROAD) == pytest.approx(500.0 / 2400.0)
        assert _feature_value(attrs, RouteFeature.SHARE_STEPS) == pytest.approx(700.0 / 2400.0)
        assert _feature_value(attrs, RouteFeature.OVERLAP_RATIO) == pytest.approx(0.0)
        assert _feature_value(attrs, RouteFeature.ELEVATION_GAIN_PER_KM) > 0.0
        assert _feature_value(attrs, RouteFeature.LOOP_AREA_PER_KM) > 0.0

    def test_collect_raw_steps_falls_back_to_shortest_path(self, vectorizer_params, mock_calc):
        """Uses shortest_path fallback when consecutive path nodes are not directly connected."""
        graph = _build_simple_graph()
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)

        steps = vec._collect_raw_steps([1, 3], graph)

        assert [(u, v) for u, v, _ in steps] == [(1, 2), (2, 3)]

    def test_shortest_subpath_steps_returns_empty_when_disconnected(self, vectorizer_params, mock_calc):
        """Returns an empty list when no path exists between two nodes in raw_graph."""
        graph = nx.MultiDiGraph()
        graph.add_node(1, y=52.2, x=21.0)
        graph.add_node(2, y=52.3, x=21.1)
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)

        assert vec._shortest_subpath_steps(graph, 1, 2) == []

    def test_best_edge_dict_picks_shortest_parallel_edge(self):
        """Selects the edge with the smallest length when multiple parallel edges exist."""
        graph = nx.MultiDiGraph()
        graph.add_node(1, y=52.2, x=21.0)
        graph.add_node(2, y=52.21, x=21.0)
        graph.add_edge(1, 2, key=0, length=900.0, highway="primary")
        graph.add_edge(1, 2, key=1, length=450.0, highway="footway")

        best = Vectorizer._best_edge_dict(graph, 1, 2)
        assert best is not None
        assert best["length"] == pytest.approx(450.0)
        assert best["highway"] == "footway"


class TestVectorizerSlopeAndOverlap:
    def test_compute_windowed_slope_stats_handles_insufficient_samples(self, vectorizer_params, mock_calc):
        """Returns (0.0, 0.0) when fewer than two elevation samples are provided."""
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)

        assert vec._compute_windowed_slope_stats([]) == (0.0, 0.0)
        assert vec._compute_windowed_slope_stats([(0.0, 100.0)]) == (0.0, 0.0)

    def test_is_overlap_step_flags_revisited_edge(self, vectorizer_params, mock_calc):
        """Returns True immediately when the undirected edge key was already visited."""
        vec = Vectorizer(params=vectorizer_params, calc=mock_calc)
        edge_key = frozenset((1, 2))
        sample = _StepSample(mid_x=0.0, mid_y=0.0, heading=0.0, cum_dist=500.0, in_zone=False)

        assert vec._is_overlap_step(edge_key, sample, {edge_key}, []) is True

    def test_is_overlap_step_flags_antiparallel_nearby_corridor(self, mock_calc):
        """Flags overlap for a nearby antiparallel segment past min path separation."""
        params = VectorizerParams(
            min_path_separation_meters=100.0,
            corridor_threshold_meters=30.0,
            antiparallel_min_rad=math.radians(150.0),
            max_perpendicular_deviation_rad=math.radians(30.0),
        )
        vec = Vectorizer(params=params, calc=mock_calc)

        prev = _StepSample(mid_x=0.0, mid_y=0.0, heading=0.0, cum_dist=100.0, in_zone=False)
        curr = _StepSample(mid_x=0.0, mid_y=10.0, heading=math.pi, cum_dist=500.0, in_zone=False)

        assert vec._is_overlap_step(frozenset((3, 4)), curr, set(), [prev]) is True

    def test_overlap_ratio_flags_repeated_undirected_edge_outside_exclusion(self, mock_calc):
        """Flags repeated traversal of the same undirected edge outside the start exclusion zone."""
        params = VectorizerParams(start_finish_exclusion_meters=0.0)
        graph = nx.MultiDiGraph()
        graph.add_node(1, y=52.200, x=21.000)
        graph.add_node(2, y=52.210, x=21.000)
        graph.add_node(3, y=52.220, x=21.000)
        graph.add_edge(1, 2, key=0, length=1000.0, highway="footway")
        graph.add_edge(2, 3, key=0, length=1000.0, highway="footway")
        graph.add_edge(3, 2, key=0, length=1000.0, highway="footway")

        vec = Vectorizer(params=params, calc=mock_calc)
        raw_steps = vec._collect_raw_steps([1, 2, 3, 2], graph)
        _, overlap_ratio = vec._compute_turn_and_overlap_raw(raw_steps, graph, total_len_m=3000.0)

        assert overlap_ratio == pytest.approx(1000.0 / 3000.0)


class TestVectorizerHelpers:
    @pytest.mark.parametrize(
        ("raw_val", "expected"),
        [
            (None, "unknown"),
            (float("nan"), "unknown"),
            ("  Footway ", "footway"),
            (["", "Cycleway", "path"], "cycleway"),
            ([], "unknown"),
        ],
    )
    def test_normalize_hw_handles_scalars_collections_and_nan(self, raw_val, expected):
        """Normalizes highway values consistently across missing, NaN, and collection inputs."""
        assert Vectorizer._normalize_hw(raw_val) == expected

    def test_polygon_area_m2_computes_rectangle_area(self):
        """Computes shoelace polygon area for closed or open coordinate rings."""
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
        assert Vectorizer._polygon_area_m2(square) == pytest.approx(50.0)
        assert Vectorizer._polygon_area_m2([(0.0, 0.0), (1.0, 1.0)]) == pytest.approx(0.0)

    def test_angular_diff_rad_wraps_around_pi(self):
        """Returns the smallest undirected angular difference in radians."""
        assert Vectorizer._angular_diff_rad(0.1, 2.0 * math.pi - 0.1) == pytest.approx(0.2)
