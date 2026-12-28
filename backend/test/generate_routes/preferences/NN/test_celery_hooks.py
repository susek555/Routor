from unittest.mock import MagicMock, patch

import pytest
import src.generate_routes.preferences.NN.celery_hooks as hooks_module
from src.generate_routes.preferences.NN.celery_hooks import (
    _on_worker_process_init,
    get_preferences_model_factory,
    init_preferences_storage,
)
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig

HOOKS_MODULE_PATH = hooks_module.__name__


@pytest.fixture(autouse=True)
def reset_worker_state():
    """Resets module-level worker state before and after each test."""
    original_weights = hooks_module._state.base_weights
    original_factory = hooks_module._state.model_factory
    hooks_module._state.base_weights = None
    hooks_module._state.model_factory = None
    try:
        yield
    finally:
        hooks_module._state.base_weights = original_weights
        hooks_module._state.model_factory = original_factory


class TestGetPreferencesModelFactory:
    def test_raises_runtime_error_when_not_initialized(self):
        """Raises RuntimeError if factory has not been initialized by worker startup."""
        with pytest.raises(RuntimeError, match="worker_process_init"):
            get_preferences_model_factory()

    def test_returns_initialized_factory_instance(self):
        """Returns the factory stored in worker state."""
        expected_factory = MagicMock()
        hooks_module._state.model_factory = expected_factory

        assert get_preferences_model_factory() is expected_factory


class TestInitPreferencesStorage:
    @patch(f"{HOOKS_MODULE_PATH}.PreferencesModelFactory")
    @patch(f"{HOOKS_MODULE_PATH}.BaseWeightsCache")
    def test_initializes_base_weights_and_factory_once(self, mock_cache_cls, mock_factory_cls):
        """Loads base weights and constructs PreferencesModelFactory with given config."""
        cache_instance = MagicMock()
        factory_instance = MagicMock()
        mock_cache_cls.return_value = cache_instance
        mock_factory_cls.return_value = factory_instance

        custom_config = PreferencesNetworkConfig(hidden_dim=32)
        result = init_preferences_storage(
            checkpoint_path="/tmp/custom_base.pt",
            network_config=custom_config,
        )

        assert result is factory_instance
        assert hooks_module._state.base_weights is cache_instance
        assert hooks_module._state.model_factory is factory_instance
        assert get_preferences_model_factory() is factory_instance

        mock_cache_cls.assert_called_once_with("/tmp/custom_base.pt")
        mock_factory_cls.assert_called_once_with(
            base_weights=cache_instance,
            network_config=custom_config,
        )


class TestWorkerProcessInitSignal:
    @patch(f"{HOOKS_MODULE_PATH}.init_preferences_storage")
    def test_signal_handler_calls_init_with_defaults(self, mock_init):
        """Invokes init_preferences_storage with default arguments on worker_process_init."""
        _on_worker_process_init(sender="worker-1", signal="worker_process_init")

        mock_init.assert_called_once_with()
