import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.generate_routes.preferences.NN.storage as storage_module
import torch
from sqlalchemy.ext.asyncio import AsyncSession
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.storage import (
    BaseWeightsCache,
    LoadedModelBundle,
    PreferencesModelFactory,
)

STORAGE_MODULE_PATH = storage_module.__name__


def _sample_state_dict() -> dict[str, torch.Tensor]:
    """Creates a minimal tensor state dict for mocking network weights."""
    return {
        "weight": torch.tensor([[1.0, 2.0]], dtype=torch.float32),
        "bias": torch.tensor([0.5], dtype=torch.float32),
    }


@pytest.fixture
def mock_async_session():
    """Creates a mocked SQLAlchemy AsyncSession for factory tests."""
    return MagicMock(spec=AsyncSession)


@pytest.fixture
def network_config():
    """Creates a default PreferencesNetworkConfig for tests."""
    return PreferencesNetworkConfig()


@pytest.fixture
def mock_base_weights():
    """Creates a mocked BaseWeightsCache returning cloned CPU tensors."""
    cache = MagicMock(spec=BaseWeightsCache)
    cache.get_state_dict.side_effect = lambda: {k: v.detach().cpu().clone() for k, v in _sample_state_dict().items()}
    return cache


class TestBaseWeightsCache:
    @patch(f"{STORAGE_MODULE_PATH}.extract_state_dict")
    @patch(f"{STORAGE_MODULE_PATH}.torch.load")
    def test_loads_checkpoint_and_returns_cloned_state_dict(self, mock_load, mock_extract):
        """Loads checkpoint with weights_only=True and returns independent cloned copies."""
        raw_payload = {"state_dict": _sample_state_dict()}
        mock_load.return_value = raw_payload
        mock_extract.return_value = _sample_state_dict()

        cache = BaseWeightsCache("/tmp/base.pt")
        first = cache.get_state_dict()
        first["weight"].zero_()
        second = cache.get_state_dict()

        mock_load.assert_called_once_with("/tmp/base.pt", map_location="cpu", weights_only=True)
        mock_extract.assert_called_once_with(raw_payload)
        assert torch.equal(second["weight"], _sample_state_dict()["weight"])


class TestPreferencesModelFactoryEvaluation:
    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.PreferencesNetwork")
    @patch(f"{STORAGE_MODULE_PATH}.get_preferences_model_by_user_id", new_callable=AsyncMock)
    async def test_build_for_evaluation_uses_base_weights_when_no_record(
        self,
        mock_get_record,
        mock_network_cls,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Builds a bundle with base weights and used_base_weights=True when DB has no record."""
        mock_get_record.return_value = None
        net_instance = MagicMock()
        mock_network_cls.return_value = net_instance

        factory = PreferencesModelFactory(
            base_weights=mock_base_weights,
            network_config=network_config,
            min_ratings_for_eval=5,
        )
        user_id = uuid.uuid4()

        bundle = await factory.build_for_evaluation(mock_async_session, user_id)

        assert isinstance(bundle, LoadedModelBundle)
        assert bundle.model is net_instance
        assert bundle.last_processed_seq == 0
        assert bundle.used_base_weights is True
        mock_get_record.assert_awaited_once_with(mock_async_session, user_id)
        net_instance.load_state_dict.assert_called_once()
        net_instance.eval.assert_called_once_with()

    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.PreferencesNetwork")
    @patch(f"{STORAGE_MODULE_PATH}.get_preferences_model_by_user_id", new_callable=AsyncMock)
    async def test_build_for_evaluation_uses_base_weights_below_threshold(
        self,
        mock_get_record,
        mock_network_cls,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Uses base weights when last_processed_seq is below min_ratings_for_eval."""
        record = MagicMock(last_processed_seq=4, weights_blob=b"blob")
        mock_get_record.return_value = record
        net_instance = MagicMock()
        mock_network_cls.return_value = net_instance

        factory = PreferencesModelFactory(
            base_weights=mock_base_weights,
            network_config=network_config,
            min_ratings_for_eval=5,
        )

        bundle = await factory.build_for_evaluation(mock_async_session, uuid.uuid4())

        assert bundle.last_processed_seq == 4
        assert bundle.used_base_weights is True

    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.deserialize_state_dict")
    @patch(f"{STORAGE_MODULE_PATH}.PreferencesNetwork")
    @patch(f"{STORAGE_MODULE_PATH}.get_preferences_model_by_user_id", new_callable=AsyncMock)
    async def test_build_for_evaluation_uses_user_weights_at_or_above_threshold(
        self,
        mock_get_record,
        mock_network_cls,
        mock_deserialize,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Deserializes user weights when last_processed_seq meets min_ratings_for_eval."""
        record = MagicMock(last_processed_seq=5, weights_blob=b"user-blob")
        mock_get_record.return_value = record
        user_state = {"weight": torch.tensor([[9.0, 9.0]])}
        mock_deserialize.return_value = user_state

        net_instance = MagicMock()
        mock_network_cls.return_value = net_instance

        factory = PreferencesModelFactory(
            base_weights=mock_base_weights,
            network_config=network_config,
            min_ratings_for_eval=5,
        )

        bundle = await factory.build_for_evaluation(mock_async_session, uuid.uuid4())

        assert bundle.last_processed_seq == 5
        assert bundle.used_base_weights is False
        mock_deserialize.assert_called_once_with(b"user-blob")
        net_instance.load_state_dict.assert_called_once_with(user_state, strict=True)


class TestPreferencesModelFactoryTrainingAndSave:
    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.PreferencesNetwork")
    @patch(f"{STORAGE_MODULE_PATH}.get_preferences_model_by_user_id", new_callable=AsyncMock)
    async def test_build_for_training_uses_base_weights_when_seq_is_zero(
        self,
        mock_get_record,
        mock_network_cls,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Uses base weights for training when record is missing or last_processed_seq is 0."""
        mock_get_record.return_value = MagicMock(last_processed_seq=0, weights_blob=b"unused")
        net_instance = MagicMock()
        mock_network_cls.return_value = net_instance

        factory = PreferencesModelFactory(base_weights=mock_base_weights, network_config=network_config)
        bundle = await factory.build_for_training(mock_async_session, uuid.uuid4())

        assert bundle.last_processed_seq == 0
        assert bundle.used_base_weights is True

    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.deserialize_state_dict")
    @patch(f"{STORAGE_MODULE_PATH}.PreferencesNetwork")
    @patch(f"{STORAGE_MODULE_PATH}.get_preferences_model_by_user_id", new_callable=AsyncMock)
    async def test_build_for_training_loads_existing_user_weights(
        self,
        mock_get_record,
        mock_network_cls,
        mock_deserialize,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Loads persisted user weights for training when last_processed_seq > 0."""
        mock_get_record.return_value = MagicMock(last_processed_seq=2, weights_blob=b"saved-blob")
        user_state = _sample_state_dict()
        mock_deserialize.return_value = user_state
        net_instance = MagicMock()
        mock_network_cls.return_value = net_instance

        factory = PreferencesModelFactory(base_weights=mock_base_weights, network_config=network_config)
        bundle = await factory.build_for_training(mock_async_session, uuid.uuid4())

        assert bundle.last_processed_seq == 2
        assert bundle.used_base_weights is False
        net_instance.load_state_dict.assert_called_once_with(user_state, strict=True)

    @pytest.mark.asyncio
    @patch(f"{STORAGE_MODULE_PATH}.upsert_preferences_model", new_callable=AsyncMock)
    @patch(f"{STORAGE_MODULE_PATH}.serialize_state_dict")
    @patch(f"{STORAGE_MODULE_PATH}.clone_state_dict_cpu")
    async def test_save_after_training_clones_serializes_and_upserts(
        self,
        mock_clone_cpu,
        mock_serialize,
        mock_upsert,
        mock_base_weights,
        network_config,
        mock_async_session,
    ):
        """Clones model weights to CPU, serializes to bytes, and upserts DB record."""
        state = _sample_state_dict()
        mock_clone_cpu.return_value = state
        mock_serialize.return_value = b"serialized-weights"
        model = MagicMock()
        user_id = uuid.uuid4()

        factory = PreferencesModelFactory(base_weights=mock_base_weights, network_config=network_config)
        await factory.save_after_training(
            session=mock_async_session,
            user_id=user_id,
            model=model,
            last_processed_seq=12,
        )

        mock_clone_cpu.assert_called_once_with(model)
        mock_serialize.assert_called_once_with(state)
        mock_upsert.assert_awaited_once_with(
            session=mock_async_session,
            user_id=user_id,
            weights_blob=b"serialized-weights",
            last_processed_seq=12,
        )
