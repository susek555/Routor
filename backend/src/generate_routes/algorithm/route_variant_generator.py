from dataclasses import dataclass, field

from src.generate_routes.algorithm.checkpoint_refiner import CheckpointRefiner
from src.generate_routes.algorithm.checkpoints_generator import CheckpointsGenerator
from src.generate_routes.algorithm.evaluator import RouteEvaluator
from src.generate_routes.algorithm.evaluator_params import EvaluatorParams
from src.generate_routes.algorithm.snapper import Snapper
from src.generate_routes.algorithm.subgrapher import Subgrapher
from src.generate_routes.algorithm.vns.vns_generator import VNSLoopGenerator
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.generated_route_variant import GeneratedRouteVariant
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.data.map import Map
from src.generate_routes.graph_builder.graph_converter import GraphConverter
from src.generate_routes.preferences.vectorizer import Vectorizer


@dataclass
class RouteVariantGeneratorParams:
    vns_params: VNSParams = field(default_factory=VNSParams)
    evaluator_params: EvaluatorParams = field(default_factory=EvaluatorParams)


@dataclass
class GraphPipelineContext:
    raw_graph: Map
    simple_graph: Map
    converter: GraphConverter
    snapper: Snapper


class RouteVariantGenerator:
    """Generates, reconstructs, and vectorizes single VNS route variants."""

    def __init__(
        self,
        graph_ctx: GraphPipelineContext,
        vectorizer: Vectorizer,
        params: RouteVariantGeneratorParams | None = None,
    ) -> None:
        self.graph_ctx = graph_ctx
        self.vectorizer = vectorizer
        self.params = params or RouteVariantGeneratorParams()

    def _resolve_vns_params(self, target_distance_m: float) -> VNSParams:
        return VNSParams(
            **{
                **vars(self.params.vns_params),
                "target_distance": target_distance_m,
            }
        )

    def generate(
        self,
        variant_index: int,
        center: GeoPoint,
        checkpoint_radius_m: float,
        target_distance_m: float,
    ) -> GeneratedRouteVariant | None:
        """Runs a single VNS variant for given center, checkpoint radius, and target distance."""
        snapper = self.graph_ctx.snapper
        start_node_id, snapped_center = snapper.snap_point(center)

        raw_checkpoints = CheckpointsGenerator.generate_checkpoints(
            center=center,
            radius=checkpoint_radius_m,
        )
        snapped_pairs = snapper.snap_points(raw_checkpoints)

        snapped_node_ids = [start_node_id] + [node_id for node_id, _ in snapped_pairs]
        snapped_checkpoints = [pt for _, pt in snapped_pairs]
        points_chain = [snapped_center] + snapped_checkpoints

        stage_subgraphs = Subgrapher.extract_subgraphs(
            map_graph=self.graph_ctx.simple_graph,
            checkpoints=points_chain,
            checkpoint_node_ids=snapped_node_ids,
        )

        refined_node_ids, stage_subgraphs = CheckpointRefiner.refine_stage_checkpoints(
            stage_subgraphs=stage_subgraphs,
            checkpoint_node_ids=snapped_node_ids,
            target_distance_meters=target_distance_m,
        )

        evaluator = RouteEvaluator(
            stage_graphs=stage_subgraphs,
            target_distance=target_distance_m,
            params=self.params.evaluator_params,
        )

        vns_generator = VNSLoopGenerator(
            params=self._resolve_vns_params(target_distance_m),
            checkpoints=refined_node_ids,
            stage_graphs=stage_subgraphs,
            evaluator=evaluator,
        )

        route_nodes, route_fitness = vns_generator.generate_route()
        if not route_nodes or route_fitness is None:
            return None

        converter = self.graph_ctx.converter
        original_node_path = converter.expand_node_path_to_original(route_nodes)
        reconstructed_pts, actual_distance = converter.reconstruct_geometry_from_original_nodes(original_node_path)

        route_attributes = self.vectorizer.vectorize(
            original_node_path=original_node_path,
            raw_graph=self.graph_ctx.raw_graph,
            target_distance_m=target_distance_m,
        )

        return GeneratedRouteVariant(
            variant_index=variant_index,
            route_nodes=route_nodes,
            original_node_path=original_node_path,
            reconstructed_points=reconstructed_pts,
            actual_distance_m=float(actual_distance),
            fitness_score=float(route_fitness),
            attributes=route_attributes,
        )
