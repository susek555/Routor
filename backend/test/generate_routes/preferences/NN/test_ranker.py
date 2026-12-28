from unittest.mock import MagicMock

import numpy as np
import pytest
import torch
from src.generate_routes.data.route_attributes import FEATURE_NAMES
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.network import PreferencesNetwork
from src.generate_routes.preferences.NN.ranker import RouteRanker


def _make_variant(index: int, values: np.ndarray) -> MagicMock:
    """Creates a mocked GeneratedRouteVariant with a deterministic attribute array."""
    variant = MagicMock()
    variant.variant_index = index
    variant.attributes.to_array.return_value = values
    return variant


@pytest.fixture
def network_config():
    """Creates a deterministic PreferencesNetworkConfig for ranker tests."""
    return PreferencesNetworkConfig(
        in_features=len(FEATURE_NAMES),
        hidden_dim=16,
        dropout=0.0,
    )


class TestRouteRankerFeatureMatrix:
    def test_build_feature_matrix_stacks_valid_variants(self, network_config):
        """Builds a float32 [N, F] feature matrix matching expected feature dimensions."""
        model = PreferencesNetwork(network_config)
        ranker = RouteRanker()

        arr_0 = np.full(len(FEATURE_NAMES), 0.25, dtype=np.float64)
        arr_1 = np.full(len(FEATURE_NAMES), 0.75, dtype=np.float64)
        variants = [_make_variant(0, arr_0), _make_variant(1, arr_1)]

        matrix = ranker._build_feature_matrix(model, variants)

        assert matrix.shape == (2, len(FEATURE_NAMES))
        assert matrix.dtype == np.float32
        assert np.allclose(matrix[0], 0.25)
        assert np.allclose(matrix[1], 0.75)

    def test_build_feature_matrix_raises_on_dimension_mismatch(self, network_config):
        """Raises ValueError including variant_index when attribute length mismatches expected dim."""
        model = PreferencesNetwork(network_config)
        ranker = RouteRanker()

        bad_variant = _make_variant(7, np.ones(len(FEATURE_NAMES) + 2, dtype=np.float32))

        with pytest.raises(ValueError, match="variant_index=7"):
            ranker._build_feature_matrix(model, [bad_variant])

    def test_build_feature_matrix_falls_back_to_feature_names_when_config_empty(self):
        """Uses FEATURE_NAMES length when model.config.feature_cols is empty."""
        model = MagicMock()
        model.config.feature_cols = ()
        ranker = RouteRanker()

        variant = _make_variant(0, np.zeros(len(FEATURE_NAMES), dtype=np.float32))
        matrix = ranker._build_feature_matrix(model, [variant])

        assert matrix.shape == (1, len(FEATURE_NAMES))


class TestRouteRankerScore:
    def test_score_returns_empty_list_for_empty_variants(self, network_config):
        """Returns an empty list without running inference when variants is empty."""
        model = PreferencesNetwork(network_config)
        ranker = RouteRanker()

        assert ranker.score(model, []) == []

    def test_score_matches_model_forward_and_restores_training_mode(self, network_config):
        """Scores variants in batches, returns float list, and restores original training mode."""
        model = PreferencesNetwork(network_config)
        model.train()

        ranker = RouteRanker()
        ranker.BATCH_SIZE = 2

        values = [np.linspace(0.0, 1.0, len(FEATURE_NAMES), dtype=np.float32) * (i + 1) * 0.1 for i in range(5)]
        variants = [_make_variant(i, arr) for i, arr in enumerate(values)]

        scores = ranker.score(model, variants)

        assert len(scores) == 5
        assert all(isinstance(s, float) for s in scores)
        assert model.training is True

        model.eval()
        with torch.no_grad():
            expected = model(torch.from_numpy(np.stack(values, axis=0))).numpy()
        assert np.allclose(scores, expected, atol=1e-6)

    def test_score_restores_training_mode_even_if_forward_raises(self, network_config):
        """Restores model.train() inside finally block when forward pass raises an error."""
        model = PreferencesNetwork(network_config)
        model.train()

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(model, "forward", MagicMock(side_effect=RuntimeError("forward boom")))
            ranker = RouteRanker()
            variants = [_make_variant(0, np.zeros(len(FEATURE_NAMES), dtype=np.float32))]

            with pytest.raises(RuntimeError, match="forward boom"):
                ranker.score(model, variants)

        assert model.training is True
