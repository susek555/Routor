import logging

import networkx as nx
import redis

from src.api.data.task_payload import TaskPayload
from src.api.data.task_state import (
    FailedTaskStatePayload,
    ProgressTaskStatePayload,
    TaskState,
    TaskStateEnum,
)
from src.api.exceptions.exceptions import GraphGenerationError
from src.database.dto.route import CalculatedVariantDTO
from src.database.query.route import save_route_variants_sync
from src.firebase_notification import send_push_notification
from src.generate_routes.algorithm.checkpoint_refiner import CheckpointRefiner
from src.generate_routes.algorithm.checkpoints_generator import CheckpointsGenerator
from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator
from src.generate_routes.algorithm.evaluator import RouteEvaluator
from src.generate_routes.algorithm.evaluator_params import EvaluatorParams
from src.generate_routes.algorithm.snapper import Snapper
from src.generate_routes.algorithm.subgrapher import Subgrapher
from src.generate_routes.algorithm.vns.vns_generator import VNSLoopGenerator
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.graph_builder.graph_builder import GraphBuilder
from src.generate_routes.graph_builder.graph_converter import GraphConverter
from src.generate_routes.preferences.vectorizer import Vectorizer
from src.generate_routes.preferences.vectorizer_params import VectorizerParams
from src.generate_routes.worker_app import REDIS_URL, celery_app, ws_channel_prefix, ws_state_key_prefix

logger = logging.getLogger(__name__)


def update_task_state(task_id: str, payload: TaskState, r: redis.Redis):
    data = payload.model_dump_json()
    state_key = f"{ws_state_key_prefix}:{task_id}"
    channel = f"{ws_channel_prefix}:{task_id}"

    # TTL = 30 minutes
    r.set(state_key, data, ex=1800)

    # Inform active WebSocket clients about the state change
    r.publish(channel, data)


@celery_app.task(bind=True, name="generate_routes.generate")
def generate_route_task(self, payload_dict: dict):
    payload = TaskPayload.model_validate(payload_dict)
    task_id = self.request.id

    logger.info(f"Starting route generation task with ID {task_id} for user {payload.user_id}...")
    r = redis.Redis.from_url(REDIS_URL)
    dist_calc = AreaDistanceCalculator.get_instance()

    try:
        center = payload.center
        target_distance_meters = float(payload.target_distance)
        RADIUS_FACTOR = 0.5  # Factor to determine the radius of the area to consider for route generation
        radius_meters = target_distance_meters * RADIUS_FACTOR

        # --- 0. CONFIGURE DISTANCE CALCULATOR ---
        dist_calc.configure(ref_lat=center.latitude)

        # --- 1. LOADING GRAPH ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.LOADING_GRAPH), r)
        raw_graph = GraphBuilder.build_graph(center, radius_meters)
        if raw_graph is None or len(raw_graph.nodes) == 0:
            raise GraphGenerationError("Unable to retrieve road network for the specified location.")

        # --- 2. SIMPLIFYING GRAPH ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.SIMPLIFYING_GRAPH), r)
        logger.info(f"Graph loaded with {len(raw_graph.nodes)} nodes and {len(raw_graph.edges)} edges.")
        converter = GraphConverter(original_map=raw_graph)
        simple_graph = converter.convert_graph_to_algorithm()

        snapper = Snapper(raw_map=simple_graph)
        start_node_id, snapped_center = snapper.snap_point(center)
        vns_params = VNSParams(target_distance=target_distance_meters)
        vectorizer = Vectorizer(params=VectorizerParams(), calc=dist_calc)

        # --- 3. GENERATING ROUTES ---
        total_variants = 5
        calculated_variants: list[CalculatedVariantDTO] = []

        for route_idx in range(1, total_variants + 1):
            update_task_state(
                task_id,
                TaskState(
                    state=TaskStateEnum.GENERATING_ROUTE,
                    payload=ProgressTaskStatePayload(done=route_idx - 1, total=total_variants),
                ),
                r,
            )

            raw_checkpoints = CheckpointsGenerator.generate_checkpoints(center=center, radius=radius_meters)
            snapped_pairs = snapper.snap_points(raw_checkpoints)

            snapped_node_ids = [start_node_id] + [node_id for node_id, _ in snapped_pairs]
            snapped_checkpoints = [pt for _, pt in snapped_pairs]
            points_chain = [snapped_center] + snapped_checkpoints

            stage_subgraphs = Subgrapher.extract_subgraphs(
                map_graph=simple_graph,
                checkpoints=points_chain,
                checkpoint_node_ids=snapped_node_ids,
            )

            refined_node_ids, stage_subgraphs = CheckpointRefiner.refine_stage_checkpoints(
                stage_subgraphs=stage_subgraphs,
                checkpoint_node_ids=snapped_node_ids,
                target_distance_meters=target_distance_meters,
                max_retraction_ratio=0.25,
            )

            evaluator = RouteEvaluator(
                stage_graphs=stage_subgraphs,
                target_distance=target_distance_meters,
                params=EvaluatorParams(),
            )

            vns_generator = VNSLoopGenerator(
                params=vns_params,
                checkpoints=refined_node_ids,
                stage_graphs=stage_subgraphs,
                evaluator=evaluator,
            )

            route_nodes, route_fitness = vns_generator.generate_route()
            if not route_nodes:
                logger.warning(f"Variant #{route_idx} could not find a valid loop.")
                continue

            original_node_path = converter.expand_node_path_to_original(route_nodes)
            reconstructed_pts, actual_distance = converter.reconstruct_geometry_from_original_nodes(original_node_path)

            route_attributes = vectorizer.vectorize(
                original_node_path=original_node_path,
                raw_graph=raw_graph,
                target_distance_m=target_distance_meters,
            )

            # MapLibre GeoJSON coordinates standard: [longitude, latitude]
            coordinates = [[pt.longitude, pt.latitude] for pt in reconstructed_pts]

            calculated_variants.append(
                CalculatedVariantDTO(
                    variant_index=route_idx,
                    distance_meters=int(round(actual_distance)),
                    fitness_score=float(route_fitness),
                    geojson={
                        "type": "LineString",
                        "coordinates": coordinates,
                    },
                    attributes=route_attributes,
                )
            )

        if not calculated_variants:
            raise RuntimeError("Failed to generate any valid route variant for given parameters.")

        # --- 4 & 5. SAVE TO DATABASE (with attributes) ---
        save_route_variants_sync(
            task_id=task_id,
            user_id=payload.user_id,
            variants=calculated_variants,
        )
        logger.info(f"Saved {len(calculated_variants)} route variants to the database for task {task_id}.")

        # --- 6. TASK FINISHED ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.COMPLETED), r)

        # --- 7. PUSH NOTIFICATION (FIREBASE) ---
        # if payload.fcm_token:
        #     send_push_notification(
        #         fcm_token=payload.fcm_token,
        #         title="Trasy są gotowe!",
        #         body=f"Wygenerowano {len(calculated_variants)} alternatywnych propozycji treningu.",
        #     )

        logger.info(f"Route task {task_id} completed. Generated {len(calculated_variants)} routes.")

    except Exception as exc:
        logger.exception(f"Fatal error during route generation for {task_id}")
        error_msg = str(exc).strip() or "Unknown algorithmic error."

        update_task_state(
            task_id,
            TaskState(
                state=TaskStateEnum.FAILED,
                payload=FailedTaskStatePayload(error_message=error_msg),
            ),
            r,
        )
        raise exc
    finally:
        dist_calc.reset()
