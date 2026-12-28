from unittest.mock import MagicMock, patch

import pytest
import src.generate_routes.algorithm.route_variant_generator as generator_module
from src.generate_routes.algorithm.route_variant_generator import (
    GraphPipelineContext,
    RouteVariantGenerator,
    RouteVariantGeneratorParams,
)
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.generated_route_variant import GeneratedRouteVariant
from src.generate_routes.data.geo_point import GeoPoint

GENERATOR_MODULE_PATH = generator_module.__name__


@pytest.fixture
def graph_ctx():
    """Creates a GraphPipelineContext with mocked collaborators."""
    snapper = MagicMock()
    converter = MagicMock()
    raw_graph = MagicMock()
    simple_graph = MagicMock()

    return GraphPipelineContext(
        raw_graph=raw_graph,
        simple_graph=simple_graph,
        converter=converter,
        snapper=snapper,
    )


@pytest.fixture
def vectorizer():
    """Creates a mocked route Vectorizer."""
    vec = MagicMock()
    vec.vectorize.return_value = {"park_ratio": 0.55}
    return vec


@pytest.fixture
def center_point():
    return GeoPoint(latitude=52.2297, longitude=21.0122)


@pytest.fixture
def generator_params():
    """Provides RouteVariantGeneratorParams with a valid VNSParams instance."""
    return RouteVariantGeneratorParams(vns_params=VNSParams(target_distance=5000.0))


class TestRouteVariantGeneratorParams:
    def test_accepts_custom_nested_params(self, generator_params):
        """Stores provided VNSParams and EvaluatorParams instances."""
        assert isinstance(generator_params.vns_params, VNSParams)
        assert generator_params.vns_params.target_distance == pytest.approx(5000.0)
        assert generator_params.evaluator_params is not None


class TestRouteVariantGeneratorResolveVnsParams:
    def test_overrides_target_distance_without_mutating_base_params(self, graph_ctx, vectorizer):
        """Returns a new VNSParams copy with target_distance set to target_distance_m."""
        base_vns = VNSParams(target_distance=5000.0)
        params = RouteVariantGeneratorParams(vns_params=base_vns)
        generator = RouteVariantGenerator(graph_ctx=graph_ctx, vectorizer=vectorizer, params=params)

        resolved = generator._resolve_vns_params(12500.0)

        assert resolved is not base_vns
        assert resolved.target_distance == pytest.approx(12500.0)
        assert base_vns.target_distance == pytest.approx(5000.0)


class TestRouteVariantGeneratorGenerate:
    @patch(f"{GENERATOR_MODULE_PATH}.VNSLoopGenerator")
    @patch(f"{GENERATOR_MODULE_PATH}.RouteEvaluator")
    @patch(f"{GENERATOR_MODULE_PATH}.CheckpointRefiner.refine_stage_checkpoints")
    @patch(f"{GENERATOR_MODULE_PATH}.Subgrapher.extract_subgraphs")
    @patch(f"{GENERATOR_MODULE_PATH}.CheckpointsGenerator.generate_checkpoints")
    def test_generate_success_returns_variant_and_calls_pipeline_in_order(
        self,
        mock_gen_checkpoints,
        mock_extract_subgraphs,
        mock_refine_checkpoints,
        mock_evaluator_cls,
        mock_vns_cls,
        graph_ctx,
        vectorizer,
        center_point,
        generator_params,
    ):
        """Runs full snap, subgraph, refine, VNS, reconstruction, and vectorization pipeline."""
        snapped_center = GeoPoint(latitude=52.2300, longitude=21.0125)
        cp_1 = GeoPoint(latitude=52.2350, longitude=21.0150)
        cp_2 = GeoPoint(latitude=52.2250, longitude=21.0100)
        snapped_cp_1 = GeoPoint(latitude=52.2351, longitude=21.0151)
        snapped_cp_2 = GeoPoint(latitude=52.2251, longitude=21.0101)

        graph_ctx.snapper.snap_point.return_value = (100, snapped_center)
        mock_gen_checkpoints.return_value = [cp_1, cp_2]
        graph_ctx.snapper.snap_points.return_value = [(101, snapped_cp_1), (102, snapped_cp_2)]

        raw_subgraphs = [MagicMock(), MagicMock()]
        refined_subgraphs = [MagicMock(), MagicMock()]
        mock_extract_subgraphs.return_value = raw_subgraphs
        mock_refine_checkpoints.return_value = ([100, 101, 102], refined_subgraphs)

        evaluator_instance = MagicMock()
        mock_evaluator_cls.return_value = evaluator_instance

        vns_instance = MagicMock()
        vns_instance.generate_route.return_value = ([100, 101, 102, 100], 0.91)
        mock_vns_cls.return_value = vns_instance

        expanded_path = [100, 1001, 101, 1002, 102, 100]
        reconstructed_pts = [snapped_center, snapped_cp_1, snapped_cp_2, snapped_center]
        graph_ctx.converter.expand_node_path_to_original.return_value = expanded_path
        graph_ctx.converter.reconstruct_geometry_from_original_nodes.return_value = (
            reconstructed_pts,
            10120,
        )

        generator = RouteVariantGenerator(
            graph_ctx=graph_ctx,
            vectorizer=vectorizer,
            params=generator_params,
        )
        result = generator.generate(
            variant_index=2,
            center=center_point,
            checkpoint_radius_m=1500.0,
            target_distance_m=10000.0,
        )

        assert isinstance(result, GeneratedRouteVariant)
        assert result.variant_index == 2
        assert result.route_nodes == [100, 101, 102, 100]
        assert result.original_node_path == expanded_path
        assert result.reconstructed_points == reconstructed_pts
        assert result.actual_distance_m == pytest.approx(10120.0)
        assert result.fitness_score == pytest.approx(0.91)
        assert result.attributes == {"park_ratio": 0.55}

        graph_ctx.snapper.snap_point.assert_called_once_with(center_point)
        mock_gen_checkpoints.assert_called_once_with(center=center_point, radius=1500.0)
        graph_ctx.snapper.snap_points.assert_called_once_with([cp_1, cp_2])
        mock_extract_subgraphs.assert_called_once_with(
            map_graph=graph_ctx.simple_graph,
            checkpoints=[snapped_center, snapped_cp_1, snapped_cp_2],
            checkpoint_node_ids=[100, 101, 102],
        )
        mock_refine_checkpoints.assert_called_once_with(
            stage_subgraphs=raw_subgraphs,
            checkpoint_node_ids=[100, 101, 102],
            target_distance_meters=10000.0,
        )
        mock_evaluator_cls.assert_called_once_with(
            stage_graphs=refined_subgraphs,
            target_distance=10000.0,
            params=generator.params.evaluator_params,
        )
        mock_vns_cls.assert_called_once()
        assert mock_vns_cls.call_args.kwargs["checkpoints"] == [100, 101, 102]
        assert mock_vns_cls.call_args.kwargs["stage_graphs"] is refined_subgraphs
        assert mock_vns_cls.call_args.kwargs["evaluator"] is evaluator_instance
        assert mock_vns_cls.call_args.kwargs["params"].target_distance == pytest.approx(10000.0)

        vectorizer.vectorize.assert_called_once_with(
            original_node_path=expanded_path,
            raw_graph=graph_ctx.raw_graph,
            target_distance_m=10000.0,
        )

    @patch(f"{GENERATOR_MODULE_PATH}.VNSLoopGenerator")
    @patch(f"{GENERATOR_MODULE_PATH}.RouteEvaluator")
    @patch(f"{GENERATOR_MODULE_PATH}.CheckpointRefiner.refine_stage_checkpoints")
    @patch(f"{GENERATOR_MODULE_PATH}.Subgrapher.extract_subgraphs")
    @patch(f"{GENERATOR_MODULE_PATH}.CheckpointsGenerator.generate_checkpoints")
    @pytest.mark.parametrize(
        ("route_nodes", "route_fitness"),
        [
            ([], 0.85),
            (None, 0.85),
            ([100, 101, 100], None),
        ],
    )
    def test_generate_returns_none_when_vns_produces_no_valid_route(
        self,
        mock_gen_checkpoints,
        mock_extract_subgraphs,
        mock_refine_checkpoints,
        mock_evaluator_cls,
        mock_vns_cls,
        route_nodes,
        route_fitness,
        graph_ctx,
        vectorizer,
        center_point,
        generator_params,
    ):
        """Returns None and skips reconstruction/vectorization when VNS returns empty route or None fitness."""
        snapped_center = GeoPoint(latitude=52.2300, longitude=21.0125)
        graph_ctx.snapper.snap_point.return_value = (100, snapped_center)
        mock_gen_checkpoints.return_value = []
        graph_ctx.snapper.snap_points.return_value = []
        mock_extract_subgraphs.return_value = []
        mock_refine_checkpoints.return_value = ([100], [])

        vns_instance = MagicMock()
        vns_instance.generate_route.return_value = (route_nodes, route_fitness)
        mock_vns_cls.return_value = vns_instance

        generator = RouteVariantGenerator(
            graph_ctx=graph_ctx,
            vectorizer=vectorizer,
            params=generator_params,
        )
        result = generator.generate(
            variant_index=0,
            center=center_point,
            checkpoint_radius_m=1000.0,
            target_distance_m=5000.0,
        )

        assert result is None
        graph_ctx.converter.expand_node_path_to_original.assert_not_called()
        graph_ctx.converter.reconstruct_geometry_from_original_nodes.assert_not_called()
        vectorizer.vectorize.assert_not_called()
