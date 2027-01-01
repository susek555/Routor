import logging
from pathlib import Path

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
from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator
from src.generate_routes.algorithm.evaluator_params import EvaluatorParams
from src.generate_routes.algorithm.route_variant_generator import (
    GraphPipelineContext,
    RouteVariantGenerator,
    RouteVariantGeneratorParams,
)
from src.generate_routes.algorithm.snapper import Snapper
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.generated_route_variant import GeneratedRouteVariant
from src.generate_routes.graph_builder.graph_builder import GraphBuilder
from src.generate_routes.graph_builder.graph_converter import GraphConverter
from src.generate_routes.preferences.normalizer import FeatureNormalizer
from src.generate_routes.preferences.preferences_service import PreferencesService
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


def _to_calculated_variant_dto(
    variant: GeneratedRouteVariant,
    preferences_score: float = 0.0,
    personal_model_used: bool = False,
) -> CalculatedVariantDTO:
    coordinates = [[pt.longitude, pt.latitude] for pt in variant.reconstructed_points]
    return CalculatedVariantDTO(
        variant_index=variant.variant_index,
        distance_meters=int(round(variant.actual_distance_m)),
        fitness_score=float(variant.fitness_score),
        geojson={
            "type": "LineString",
            "coordinates": coordinates,
        },
        features=variant.attributes.to_feature_dict(),
        preferences_score=preferences_score,
        personal_model_used=personal_model_used,
    )


@celery_app.task(bind=True, name="generate_routes.generate")
def generate_route_task(self, payload_dict: dict) -> None:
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

        # --- 2. SIMPLIFYING GRAPH & PREPARING GENERATOR ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.SIMPLIFYING_GRAPH), r)
        logger.info(f"Graph loaded with {len(raw_graph.nodes)} nodes and {len(raw_graph.edges)} edges.")

        converter = GraphConverter(original_map=raw_graph)
        simple_graph = converter.convert_graph_to_algorithm()
        snapper = Snapper(raw_map=simple_graph)

        graph_ctx = GraphPipelineContext(
            raw_graph=raw_graph,
            simple_graph=simple_graph,
            converter=converter,
            snapper=snapper,
        )
        normalizer = FeatureNormalizer.from_json_file(
            Path("configs/normalization_bounds_12f.json"),
            clip=True,
        )
        vectorizer = Vectorizer(params=VectorizerParams(), calc=dist_calc, normalizer=normalizer)
        generator_params = RouteVariantGeneratorParams(
            vns_params=VNSParams(target_distance=target_distance_meters),
            evaluator_params=EvaluatorParams(),
        )
        variant_generator = RouteVariantGenerator(
            graph_ctx=graph_ctx,
            vectorizer=vectorizer,
            params=generator_params,
        )

        # --- 3. GENERATING ROUTES ---
        total_variants = 5
        generated_variants: list[GeneratedRouteVariant] = []

        for route_idx in range(1, total_variants + 1):
            update_task_state(
                task_id,
                TaskState(
                    state=TaskStateEnum.GENERATING_ROUTE,
                    payload=ProgressTaskStatePayload(done=route_idx - 1, total=total_variants),
                ),
                r,
            )

            variant = variant_generator.generate(
                variant_index=route_idx,
                center=center,
                checkpoint_radius_m=radius_meters,
                target_distance_m=target_distance_meters,
            )
            if variant is None:
                logger.warning(f"Variant #{route_idx} could not find a valid loop.")
                continue

            generated_variants.append(variant)

        if not generated_variants:
            raise RuntimeError("Failed to generate any valid route variant for given parameters.")

        # --- 4. Preferences ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.INCLUDING_PREFERENCES), r)

        preferences_service = PreferencesService()
        preferences_scores, used_base_weights = preferences_service.score_sync(
            user_id=payload.user_id,
            variants=generated_variants,
        )
        personal_model_used = not used_base_weights

        # --- 5. SAVE TO DATABASE (with attributes) ---
        calculated_variants = [
            _to_calculated_variant_dto(
                variant,
                preferences_score=score,
                personal_model_used=personal_model_used,
            )
            for variant, score in zip(generated_variants, preferences_scores, strict=True)
        ]
        save_route_variants_sync(
            task_id=task_id,
            user_id=payload.user_id,
            variants=calculated_variants,
        )
        logger.info(f"Saved {len(calculated_variants)} route variants to the database for task {task_id}.")

        # --- 6. TASK FINISHED ---
        update_task_state(task_id, TaskState(state=TaskStateEnum.COMPLETED), r)

        # --- 7. PUSH NOTIFICATION (FIREBASE) ---
        if payload.fcm_token:
            send_push_notification(
                device_token=payload.fcm_token,
                title="Routes are ready!",
                body=f"Generated {len(calculated_variants)} alternative training proposals.",
                task_id=task_id,
            )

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
