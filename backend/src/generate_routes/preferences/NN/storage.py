from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

import torch
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.queries.preferences_models import (
    get_preferences_model_by_user_id,
    upsert_preferences_model,
)
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.network import (
    PreferencesNetwork,
    clone_state_dict_cpu,
)
from src.generate_routes.preferences.NN.serialization import (
    clone_state_dict,
    deserialize_state_dict,
    serialize_state_dict,
)

MIN_RATINGS_FOR_PERSONALIZED_EVAL = 5


@dataclass(frozen=True)
class LoadedModelBundle:
    model: PreferencesNetwork
    anchor_state_dict: dict[str, torch.Tensor]
    last_processed_seq: int
    used_base_weights: bool


class BaseWeightsCache:
    """Process-local holder for immutable base checkpoint weights loaded from disk."""

    def __init__(self, checkpoint_path: str | Path) -> None:
        raw_state = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
        if not isinstance(raw_state, dict):
            raise ValueError("Base checkpoint must contain a state_dict")
        self._state_dict: dict[str, torch.Tensor] = clone_state_dict(raw_state)

    def get_state_dict(self) -> dict[str, torch.Tensor]:
        return clone_state_dict(self._state_dict)


class PreferencesModelFactory:
    """Factory and DB persistence wrapper for per-user PreferencesNetwork instances."""

    def __init__(
        self,
        base_weights: BaseWeightsCache,
        network_config: PreferencesNetworkConfig,
        min_ratings_for_eval: int = MIN_RATINGS_FOR_PERSONALIZED_EVAL,
    ) -> None:
        self._base_weights = base_weights
        self._network_config = network_config
        self._min_ratings_for_eval = min_ratings_for_eval

    def _build_network(self, state_dict: dict[str, torch.Tensor]) -> PreferencesNetwork:
        model = PreferencesNetwork(self._network_config)
        model.load_state_dict(state_dict, strict=True)
        model.eval()
        return model

    async def build_for_evaluation(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
    ) -> LoadedModelBundle:
        """Returns a model for scoring: base weights if < 5 ratings trained, else user weights."""
        anchor = self._base_weights.get_state_dict()
        record = await get_preferences_model_by_user_id(session, user_id)

        if record is None or record.last_processed_seq < self._min_ratings_for_eval:
            last_seq = 0 if record is None else int(record.last_processed_seq)
            return LoadedModelBundle(
                model=self._build_network(anchor),
                anchor_state_dict=anchor,
                last_processed_seq=last_seq,
                used_base_weights=True,
            )

        user_state = deserialize_state_dict(record.weights_blob)
        return LoadedModelBundle(
            model=self._build_network(user_state),
            anchor_state_dict=anchor,
            last_processed_seq=int(record.last_processed_seq),
            used_base_weights=False,
        )

    async def build_for_training(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
    ) -> LoadedModelBundle:
        """Returns a model for fine-tuning: base weights only if never trained yet."""
        anchor = self._base_weights.get_state_dict()
        record = await get_preferences_model_by_user_id(session, user_id)

        if record is None or record.last_processed_seq == 0:
            return LoadedModelBundle(
                model=self._build_network(anchor),
                anchor_state_dict=anchor,
                last_processed_seq=0,
                used_base_weights=True,
            )

        user_state = deserialize_state_dict(record.weights_blob)
        return LoadedModelBundle(
            model=self._build_network(user_state),
            anchor_state_dict=anchor,
            last_processed_seq=int(record.last_processed_seq),
            used_base_weights=False,
        )

    async def save_after_training(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        model: PreferencesNetwork,
        last_processed_seq: int,
    ) -> None:
        """Serializes trained model weights and upserts them for the user."""
        state_dict = clone_state_dict_cpu(model)
        blob = serialize_state_dict(state_dict)
        await upsert_preferences_model(
            session=session,
            user_id=user_id,
            weights_blob=blob,
            last_processed_seq=last_processed_seq,
        )
