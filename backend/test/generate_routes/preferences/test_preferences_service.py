import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import src.generate_routes.preferences.preferences_service as service_module
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import RouteRating
from src.generate_routes.data.route_attributes import FEATURE_NAMES
from src.generate_routes.preferences.NN.config import FinetuneConfig
from src.generate_routes.preferences.NN.trainer import FinetuneResult, RatingRecord
from src.generate_routes.preferences.preferences_service import PreferencesService

SERVICE_MODULE_PATH = service_module.__name__


@pytest.fixture
def mock_async_session():
    """Creates a mocked SQLAlchemy AsyncSession for service unit tests."""
    session = MagicMock(spec=AsyncSession)
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def mock_factory():
    """Creates a mocked PreferencesModelFactory with evaluation and training bundles."""
    factory = MagicMock()
    eval_bundle = MagicMock()
    eval_bundle.model = MagicMock()
    eval_bundle.used_base_weights = False

    train_bundle = MagicMock()
    train_bundle.model = MagicMock()
    train_bundle.model.config.base_version = "base-v1"
    train_bundle.last_processed_seq = 10
    train_bundle.anchor_state_dict = {"weight": "anchor"}

    factory.build_for_evaluation = AsyncMock(return_value=eval_bundle)
    factory.build_for_training = AsyncMock(return_value=train_bundle)
    factory.save_after_training = AsyncMock()
    return factory


def _make_finetune_result(*, trained: bool, last_processed_seq: int) -> MagicMock:
    """Creates a mocked FinetuneResult with the fields consumed by PreferencesService."""
    result = MagicMock(spec=FinetuneResult)
    result.trained = trained
    result.last_processed_seq = last_processed_seq
    return result


class TestPreferencesServiceMapping:
    def test_features_to_vector_preserves_feature_names_order(self):
        """Maps feature dict to a float32 array aligned with FEATURE_NAMES and defaults missing keys to 0.0."""
        features = {name: float(idx + 1) for idx, name in enumerate(FEATURE_NAMES[:2])}

        vec = PreferencesService._features_to_vector(features)

        assert isinstance(vec, np.ndarray)
        assert vec.dtype == np.float32
        assert vec.shape == (len(FEATURE_NAMES),)
        assert vec[0] == pytest.approx(1.0)
        assert vec[1] == pytest.approx(2.0)
        if len(FEATURE_NAMES) > 2:
            assert vec[2] == pytest.approx(0.0)

    def test_ratings_to_records_skips_incomplete_rows(self):
        """Filters out RouteRating entries missing seq_num or rating."""
        service = PreferencesService()
        rows = [
            MagicMock(spec=RouteRating, seq_num=None, rating=4.0, features={}),
            MagicMock(spec=RouteRating, seq_num=2, rating=None, features={}),
            MagicMock(spec=RouteRating, seq_num=3, rating=5.0, features={FEATURE_NAMES[0]: 0.75}),
        ]

        records = service._ratings_to_records(rows)

        assert len(records) == 1
        assert isinstance(records[0], RatingRecord)
        assert records[0].seq_num == 3
        assert records[0].rating == pytest.approx(5.0)
        assert records[0].feature_vec[0] == pytest.approx(0.75)


class TestPreferencesServiceScore:
    @pytest.mark.asyncio
    async def test_score_returns_empty_list_for_empty_variants(self, mock_async_session, mock_factory):
        """Returns an empty list and base-weights flag without building model when no variants are provided."""
        ranker = MagicMock()
        service = PreferencesService(model_factory=mock_factory, ranker=ranker)

        scores, used_base_weights = await service.score(mock_async_session, uuid.uuid4(), [])

        assert scores == []
        assert used_base_weights is True
        mock_factory.build_for_evaluation.assert_not_awaited()
        ranker.score.assert_not_called()

    @pytest.mark.asyncio
    async def test_score_builds_bundle_and_delegates_to_ranker(self, mock_async_session, mock_factory):
        """Evaluates variants via factory evaluation bundle and ranker."""
        ranker = MagicMock()
        ranker.score.return_value = [0.9, 0.4]
        service = PreferencesService(model_factory=mock_factory, ranker=ranker)
        user_id = uuid.uuid4()
        variants = [MagicMock(), MagicMock()]

        scores, used_base_weights = await service.score(mock_async_session, user_id, variants)

        assert scores == [0.9, 0.4]
        assert used_base_weights is False
        mock_factory.build_for_evaluation.assert_awaited_once_with(mock_async_session, user_id)
        ranker.score.assert_called_once_with(
            mock_factory.build_for_evaluation.return_value.model,
            variants,
        )

    def test_score_sync_returns_zeros_when_user_id_is_none(self, mock_factory):
        """Returns zeroed scores and used_base_weights=True without opening a DB session when user_id is None."""
        service = PreferencesService(model_factory=mock_factory)
        variants = [MagicMock(), MagicMock(), MagicMock()]

        assert service.score_sync(None, variants) == ([0.0, 0.0, 0.0], True)

    @patch(f"{SERVICE_MODULE_PATH}.AsyncSessionLocal")
    def test_score_sync_commits_on_success(self, mock_session_local, mock_factory):
        """Commits session and returns (scores, used_base_weights) in synchronous Celery wrapper."""
        mock_session = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.rollback = AsyncMock()
        mock_session_local.return_value.__aenter__.return_value = mock_session

        ranker = MagicMock()
        ranker.score.return_value = [0.75]
        service = PreferencesService(model_factory=mock_factory, ranker=ranker)

        scores, used_base_weights = service.score_sync(uuid.uuid4(), [MagicMock()])

        assert scores == [0.75]
        assert used_base_weights is False
        mock_session.commit.assert_awaited_once()
        mock_session.rollback.assert_not_awaited()


class TestPreferencesServiceTune:
    @pytest.mark.asyncio
    @patch(f"{SERVICE_MODULE_PATH}.UserTrainer")
    @patch(f"{SERVICE_MODULE_PATH}.get_route_ratings_by_user_and_seq_range", new_callable=AsyncMock)
    async def test_tune_computes_replay_window_and_saves_when_trained(
        self,
        mock_get_ratings,
        mock_trainer_cls,
        mock_async_session,
        mock_factory,
    ):
        """Computes min_seq_num from replay window, trains, and saves weights when trained=True."""
        base_config = FinetuneConfig()
        config = replace(
            base_config,
            replay=replace(base_config.replay, window_size=4),
        )
        service = PreferencesService(model_factory=mock_factory, finetune_config=config)

        rating_row = MagicMock(spec=RouteRating, seq_num=8, rating=4.5, features={})
        mock_get_ratings.return_value = [rating_row]

        tune_result = _make_finetune_result(trained=True, last_processed_seq=11)
        trainer_instance = MagicMock()
        trainer_instance.tune.return_value = tune_result
        mock_trainer_cls.return_value = trainer_instance

        user_id = uuid.uuid4()
        result = await service.tune(mock_async_session, user_id)

        assert result is tune_result
        mock_get_ratings.assert_awaited_once_with(
            session=mock_async_session,
            user_id=user_id,
            min_seq_num=7,
        )
        mock_factory.save_after_training.assert_awaited_once_with(
            session=mock_async_session,
            user_id=user_id,
            model=mock_factory.build_for_training.return_value.model,
            last_processed_seq=11,
        )

    @pytest.mark.asyncio
    @patch(f"{SERVICE_MODULE_PATH}.UserTrainer")
    @patch(f"{SERVICE_MODULE_PATH}.get_route_ratings_by_user_and_seq_range", new_callable=AsyncMock)
    async def test_tune_skips_save_when_not_trained(
        self,
        mock_get_ratings,
        mock_trainer_cls,
        mock_async_session,
        mock_factory,
    ):
        """Does not persist weights when trainer reports trained=False."""
        mock_get_ratings.return_value = []
        tune_result = _make_finetune_result(trained=False, last_processed_seq=10)
        mock_trainer_cls.return_value.tune.return_value = tune_result

        service = PreferencesService(model_factory=mock_factory)
        result = await service.tune(mock_async_session, uuid.uuid4())

        assert result is tune_result
        mock_factory.save_after_training.assert_not_awaited()

    @patch(f"{SERVICE_MODULE_PATH}.AsyncSessionLocal")
    def test_tune_sync_rolls_back_and_reraises_on_error(self, mock_session_local, mock_factory):
        """Rolls back session and propagates exceptions from tune_sync."""
        mock_session = MagicMock()
        mock_session.commit = AsyncMock()
        mock_session.rollback = AsyncMock()
        mock_session_local.return_value.__aenter__.return_value = mock_session

        mock_factory.build_for_training.side_effect = RuntimeError("db failure")
        service = PreferencesService(model_factory=mock_factory)

        with pytest.raises(RuntimeError, match="db failure"):
            service.tune_sync(uuid.uuid4())

        mock_session.rollback.assert_awaited_once()
        mock_session.commit.assert_not_awaited()
