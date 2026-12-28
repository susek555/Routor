from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from celery.signals import worker_process_init

from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.storage import (
    BaseWeightsCache,
    PreferencesModelFactory,
)

BASE_CHECKPOINT_PATH = Path("configs/base_preferences_network.pt")
DEFAULT_NETWORK_CONFIG = PreferencesNetworkConfig()


@dataclass
class _WorkerState:
    base_weights: BaseWeightsCache | None = None
    model_factory: PreferencesModelFactory | None = None


_state = _WorkerState()


def init_preferences_storage(
    checkpoint_path: str | Path = BASE_CHECKPOINT_PATH,
    network_config: PreferencesNetworkConfig = DEFAULT_NETWORK_CONFIG,
) -> PreferencesModelFactory:
    """Loads base weights from disk once per worker process and builds the factory."""
    _state.base_weights = BaseWeightsCache(checkpoint_path)
    _state.model_factory = PreferencesModelFactory(
        base_weights=_state.base_weights,
        network_config=network_config,
    )
    return _state.model_factory


def get_preferences_model_factory() -> PreferencesModelFactory:
    """Returns the factory initialized at worker startup."""
    if _state.model_factory is None:
        raise RuntimeError(
            "PreferencesModelFactory was not initialized. Ensure worker_process_init ran before executing tasks."
        )
    return _state.model_factory


@worker_process_init.connect
def _on_worker_process_init(**kwargs) -> None:
    init_preferences_storage()
