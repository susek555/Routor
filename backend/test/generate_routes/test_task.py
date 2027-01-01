import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import src.generate_routes.task as route_tasks
from src.api.data.task_state import TaskState, TaskStateEnum
from src.api.exceptions.exceptions import GraphGenerationError
from src.generate_routes.data.geo_point import GeoPoint
from src.generate_routes.task import generate_route_task, update_task_state

MODULE_PATH = route_tasks.__name__


@pytest.fixture
def sample_payload_dict():
    return {
        "user_id": "b1a7d6e4-9876-4f32-bb99-31741f2389a1",
        "center": {"latitude": 52.2297, "longitude": 21.0122},
        "target_distance": 10000.0,
        "fcm_token": "sample_fcm_token_123",
    }


@pytest.fixture
def mock_redis_client():
    client = MagicMock()
    client.set = MagicMock()
    client.publish = MagicMock()
    return client


def _make_variant(variant_index: int, distance_m: float = 10042.4, fitness: float = 0.95):
    return SimpleNamespace(
        variant_index=variant_index,
        actual_distance_m=distance_m,
        fitness_score=fitness,
        reconstructed_points=[
            GeoPoint(latitude=52.2298, longitude=21.0123),
            GeoPoint(latitude=52.23, longitude=21.02),
        ],
        attributes=SimpleNamespace(to_feature_dict=lambda: {"length": distance_m}),
    )


def _configure_success_mocks(
    mock_redis_from_url,
    mock_get_dist_calc,
    mock_build_graph,
    mock_graph_converter_cls,
    mock_snapper_cls,
    mock_from_json_file,
    mock_vectorizer_cls,
    mock_variant_gen_cls,
    mock_prefs_cls,
    mock_redis_client,
    variants=None,
    scores=None,
    used_base_weights: bool = True,
):
    mock_redis_from_url.return_value = mock_redis_client

    mock_dist_calc = MagicMock()
    mock_get_dist_calc.return_value = mock_dist_calc

    mock_raw_graph = MagicMock()
    mock_raw_graph.nodes = [1, 2, 3]
    mock_raw_graph.edges = [(1, 2), (2, 3)]
    mock_build_graph.return_value = mock_raw_graph

    mock_converter = MagicMock()
    mock_converter.convert_graph_to_algorithm.return_value = MagicMock()
    mock_graph_converter_cls.return_value = mock_converter

    mock_snapper_cls.return_value = MagicMock()
    mock_from_json_file.return_value = MagicMock()
    mock_vectorizer_cls.return_value = MagicMock()

    resolved_variants = variants if variants is not None else [_make_variant(i) for i in range(1, 6)]
    mock_variant_gen = MagicMock()
    mock_variant_gen.generate.side_effect = resolved_variants
    mock_variant_gen_cls.return_value = mock_variant_gen

    resolved_scores = scores if scores is not None else [0.1] * len(resolved_variants)
    mock_prefs = MagicMock()
    mock_prefs.score_sync.return_value = (resolved_scores, used_base_weights)
    mock_prefs_cls.return_value = mock_prefs

    return mock_dist_calc


class TestUpdateTaskState:
    def test_update_task_state_sets_cache_with_ttl_and_publishes(self, mock_redis_client):
        """Verifies that Redis key is saved with 1800s TTL and published to the matching channel."""
        task_id = "test-task-123"
        payload = TaskState(state=TaskStateEnum.LOADING_GRAPH)

        with (
            patch(f"{MODULE_PATH}.ws_state_key_prefix", "routes:state"),
            patch(f"{MODULE_PATH}.ws_channel_prefix", "routes"),
        ):
            update_task_state(task_id, payload, mock_redis_client)

        expected_data = payload.model_dump_json()
        expected_state_key = "routes:state:test-task-123"
        expected_channel = "routes:test-task-123"

        mock_redis_client.set.assert_called_once_with(expected_state_key, expected_data, ex=1800)
        mock_redis_client.publish.assert_called_once_with(expected_channel, expected_data)


class TestGenerateRouteTaskExecutionFlow:
    @patch(f"{MODULE_PATH}.send_push_notification")
    @patch(f"{MODULE_PATH}.save_route_variants_sync")
    @patch(f"{MODULE_PATH}.PreferencesService")
    @patch(f"{MODULE_PATH}.RouteVariantGenerator")
    @patch(f"{MODULE_PATH}.Vectorizer")
    @patch(f"{MODULE_PATH}.FeatureNormalizer.from_json_file")
    @patch(f"{MODULE_PATH}.Snapper")
    @patch(f"{MODULE_PATH}.GraphConverter")
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_generate_route_task_success_flow(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        mock_graph_converter_cls,
        mock_snapper_cls,
        mock_from_json_file,
        mock_vectorizer_cls,
        mock_variant_gen_cls,
        mock_prefs_cls,
        mock_save_variants,
        mock_send_push,
        sample_payload_dict,
        mock_redis_client,
    ):
        """Verifies full execution pipeline: state transitions, preferences scoring, DB save, push, and calc reset."""
        task_id = "task-uuid-abc"
        mock_dist_calc = _configure_success_mocks(
            mock_redis_from_url,
            mock_get_dist_calc,
            mock_build_graph,
            mock_graph_converter_cls,
            mock_snapper_cls,
            mock_from_json_file,
            mock_vectorizer_cls,
            mock_variant_gen_cls,
            mock_prefs_cls,
            mock_redis_client,
            scores=[0.1, 0.2, 0.3, 0.4, 0.5],
            used_base_weights=False,
        )

        mock_self = MagicMock()
        mock_self.request.id = task_id

        generate_route_task.run.__func__(mock_self, sample_payload_dict)

        mock_dist_calc.configure.assert_called_once_with(ref_lat=sample_payload_dict["center"]["latitude"])
        mock_dist_calc.reset.assert_called_once()

        mock_build_graph.assert_called_once_with(
            GeoPoint(**sample_payload_dict["center"]),
            sample_payload_dict["target_distance"] * 0.5,
        )
        assert mock_variant_gen_cls.return_value.generate.call_count == 5

        mock_save_variants.assert_called_once()
        save_kwargs = mock_save_variants.call_args.kwargs
        assert save_kwargs["task_id"] == task_id
        assert str(save_kwargs["user_id"]) == sample_payload_dict["user_id"]
        variants = save_kwargs["variants"]
        assert len(variants) == 5
        assert variants[0].distance_meters == 10042
        assert variants[0].fitness_score == pytest.approx(0.95)
        assert variants[0].preferences_score == pytest.approx(0.1)
        assert variants[0].personal_model_used is True
        assert variants[0].geojson["type"] == "LineString"
        assert variants[0].geojson["coordinates"] == [[21.0123, 52.2298], [21.02, 52.23]]

        mock_send_push.assert_called_once_with(
            device_token=sample_payload_dict["fcm_token"],
            title="Routes are ready!",
            body="Generated 5 alternative training proposals.",
            task_id=task_id,
        )

        published_states = [
            json.loads(call_args[0][1])["state"] for call_args in mock_redis_client.publish.call_args_list
        ]
        expected_states = [
            TaskStateEnum.LOADING_GRAPH.value,
            TaskStateEnum.SIMPLIFYING_GRAPH.value,
            *[TaskStateEnum.GENERATING_ROUTE.value] * 5,
            TaskStateEnum.INCLUDING_PREFERENCES.value,
            TaskStateEnum.COMPLETED.value,
        ]
        assert published_states == expected_states

    @patch(f"{MODULE_PATH}.send_push_notification")
    @patch(f"{MODULE_PATH}.save_route_variants_sync")
    @patch(f"{MODULE_PATH}.PreferencesService")
    @patch(f"{MODULE_PATH}.RouteVariantGenerator")
    @patch(f"{MODULE_PATH}.Vectorizer")
    @patch(f"{MODULE_PATH}.FeatureNormalizer.from_json_file")
    @patch(f"{MODULE_PATH}.Snapper")
    @patch(f"{MODULE_PATH}.GraphConverter")
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_generate_route_task_partial_valid_variants(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        mock_graph_converter_cls,
        mock_snapper_cls,
        mock_from_json_file,
        mock_vectorizer_cls,
        mock_variant_gen_cls,
        mock_prefs_cls,
        mock_save_variants,
        mock_send_push,
        sample_payload_dict,
        mock_redis_client,
    ):
        """Verifies that None variants are skipped and only valid ones are scored, saved, and notified."""
        _configure_success_mocks(
            mock_redis_from_url,
            mock_get_dist_calc,
            mock_build_graph,
            mock_graph_converter_cls,
            mock_snapper_cls,
            mock_from_json_file,
            mock_vectorizer_cls,
            mock_variant_gen_cls,
            mock_prefs_cls,
            mock_redis_client,
            variants=[
                _make_variant(1, distance_m=5000.0, fitness=0.8),
                None,
                _make_variant(3, distance_m=5100.0, fitness=0.7),
                None,
                None,
            ],
            scores=[0.6, 0.4],
            used_base_weights=True,
        )

        mock_self = MagicMock()
        mock_self.request.id = "partial-success-task"

        generate_route_task.run.__func__(mock_self, sample_payload_dict)

        mock_save_variants.assert_called_once()
        variants = mock_save_variants.call_args.kwargs["variants"]
        assert len(variants) == 2
        assert [v.preferences_score for v in variants] == [pytest.approx(0.6), pytest.approx(0.4)]
        assert all(v.personal_model_used is False for v in variants)
        mock_send_push.assert_called_once_with(
            device_token=sample_payload_dict["fcm_token"],
            title="Routes are ready!",
            body="Generated 2 alternative training proposals.",
            task_id="partial-success-task",
        )


class TestGenerateRouteTaskPushNotifications:
    @pytest.mark.parametrize("fcm_token", [""])
    @patch(f"{MODULE_PATH}.send_push_notification")
    @patch(f"{MODULE_PATH}.save_route_variants_sync")
    @patch(f"{MODULE_PATH}.PreferencesService")
    @patch(f"{MODULE_PATH}.RouteVariantGenerator")
    @patch(f"{MODULE_PATH}.Vectorizer")
    @patch(f"{MODULE_PATH}.FeatureNormalizer.from_json_file")
    @patch(f"{MODULE_PATH}.Snapper")
    @patch(f"{MODULE_PATH}.GraphConverter")
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_skips_push_when_fcm_token_missing_or_empty(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        mock_graph_converter_cls,
        mock_snapper_cls,
        mock_from_json_file,
        mock_vectorizer_cls,
        mock_variant_gen_cls,
        mock_prefs_cls,
        mock_save_variants,
        mock_send_push,
        sample_payload_dict,
        mock_redis_client,
        fcm_token,
    ):
        """Verifies Firebase push is skipped when payload has no FCM token."""
        _configure_success_mocks(
            mock_redis_from_url,
            mock_get_dist_calc,
            mock_build_graph,
            mock_graph_converter_cls,
            mock_snapper_cls,
            mock_from_json_file,
            mock_vectorizer_cls,
            mock_variant_gen_cls,
            mock_prefs_cls,
            mock_redis_client,
        )
        payload = {**sample_payload_dict, "fcm_token": fcm_token}
        mock_self = MagicMock()
        mock_self.request.id = "no-fcm-task"

        generate_route_task.run.__func__(mock_self, payload)

        mock_send_push.assert_not_called()
        mock_save_variants.assert_called_once()

    @patch(f"{MODULE_PATH}.send_push_notification", side_effect=RuntimeError("FCM timeout"))
    @patch(f"{MODULE_PATH}.save_route_variants_sync")
    @patch(f"{MODULE_PATH}.PreferencesService")
    @patch(f"{MODULE_PATH}.RouteVariantGenerator")
    @patch(f"{MODULE_PATH}.Vectorizer")
    @patch(f"{MODULE_PATH}.FeatureNormalizer.from_json_file")
    @patch(f"{MODULE_PATH}.Snapper")
    @patch(f"{MODULE_PATH}.GraphConverter")
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_push_failure_marks_task_failed_and_resets_calculator(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        mock_graph_converter_cls,
        mock_snapper_cls,
        mock_from_json_file,
        mock_vectorizer_cls,
        mock_variant_gen_cls,
        mock_prefs_cls,
        mock_save_variants,
        mock_send_push,
        sample_payload_dict,
        mock_redis_client,
    ):
        """Verifies that an exception from send_push_notification propagates, emits FAILED, and resets calc."""
        mock_dist_calc = _configure_success_mocks(
            mock_redis_from_url,
            mock_get_dist_calc,
            mock_build_graph,
            mock_graph_converter_cls,
            mock_snapper_cls,
            mock_from_json_file,
            mock_vectorizer_cls,
            mock_variant_gen_cls,
            mock_prefs_cls,
            mock_redis_client,
        )
        mock_self = MagicMock()
        mock_self.request.id = "push-fail-task"

        with pytest.raises(RuntimeError, match="FCM timeout"):
            generate_route_task.run.__func__(mock_self, sample_payload_dict)

        mock_send_push.assert_called_once()
        mock_dist_calc.reset.assert_called_once()
        last_payload = json.loads(mock_redis_client.publish.call_args_list[-1][0][1])
        assert last_payload["state"] == TaskStateEnum.FAILED.value
        assert "FCM timeout" in last_payload["payload"]["error_message"]


class TestGenerateRouteTaskExceptions:
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_empty_graph_raises_graph_generation_error_and_publishes_failed(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        sample_payload_dict,
        mock_redis_client,
    ):
        """Verifies GraphGenerationError handling when retrieved road graph has 0 nodes."""
        mock_redis_from_url.return_value = mock_redis_client
        mock_dist_calc = MagicMock()
        mock_get_dist_calc.return_value = mock_dist_calc

        mock_empty_graph = MagicMock()
        mock_empty_graph.nodes = []
        mock_build_graph.return_value = mock_empty_graph

        mock_self = MagicMock()
        mock_self.request.id = "empty-graph-task"

        with pytest.raises(GraphGenerationError) as exc_info:
            generate_route_task.run.__func__(mock_self, sample_payload_dict)

        assert "Unable to retrieve road network" in str(exc_info.value)
        mock_dist_calc.reset.assert_called_once()

        last_publish_call = mock_redis_client.publish.call_args_list[-1]
        published_payload = json.loads(last_publish_call[0][1])
        assert published_payload["state"] == TaskStateEnum.FAILED.value
        assert "Unable to retrieve road network" in published_payload["payload"]["error_message"]

    @patch(f"{MODULE_PATH}.PreferencesService")
    @patch(f"{MODULE_PATH}.RouteVariantGenerator")
    @patch(f"{MODULE_PATH}.Vectorizer")
    @patch(f"{MODULE_PATH}.FeatureNormalizer.from_json_file")
    @patch(f"{MODULE_PATH}.Snapper")
    @patch(f"{MODULE_PATH}.GraphConverter")
    @patch(f"{MODULE_PATH}.GraphBuilder.build_graph")
    @patch(f"{MODULE_PATH}.AreaDistanceCalculator.get_instance")
    @patch(f"{MODULE_PATH}.redis.Redis.from_url")
    def test_all_variants_failed_raises_runtime_error_and_publishes_failed(
        self,
        mock_redis_from_url,
        mock_get_dist_calc,
        mock_build_graph,
        mock_graph_converter_cls,
        mock_snapper_cls,
        mock_from_json_file,
        mock_vectorizer_cls,
        mock_variant_gen_cls,
        mock_prefs_cls,
        sample_payload_dict,
        mock_redis_client,
    ):
        """Verifies that failing to generate any valid loop raises RuntimeError and emits FAILED state."""
        mock_redis_from_url.return_value = mock_redis_client
        mock_dist_calc = MagicMock()
        mock_get_dist_calc.return_value = mock_dist_calc

        mock_raw_graph = MagicMock()
        mock_raw_graph.nodes = [1]
        mock_build_graph.return_value = mock_raw_graph

        mock_converter = MagicMock()
        mock_converter.convert_graph_to_algorithm.return_value = MagicMock()
        mock_graph_converter_cls.return_value = mock_converter

        mock_variant_gen = MagicMock()
        mock_variant_gen.generate.return_value = None
        mock_variant_gen_cls.return_value = mock_variant_gen

        mock_self = MagicMock()
        mock_self.request.id = "all-failed-task"

        with pytest.raises(RuntimeError) as exc_info:
            generate_route_task.run.__func__(mock_self, sample_payload_dict)

        assert "Failed to generate any valid route variant" in str(exc_info.value)
        mock_prefs_cls.assert_not_called()
        mock_dist_calc.reset.assert_called_once()

        last_publish_call = mock_redis_client.publish.call_args_list[-1]
        published_payload = json.loads(last_publish_call[0][1])
        assert published_payload["state"] == TaskStateEnum.FAILED.value
        assert "Failed to generate any valid route variant" in published_payload["payload"]["error_message"]
