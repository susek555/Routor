from unittest.mock import MagicMock

import numpy as np
import pytest
import torch
from src.generate_routes.data.route_attributes import FEATURE_NAMES, RouteAttributes
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.network import (
    PreferencesNetwork,
    attributes_to_tensor,
    clone_state_dict_cpu,
)


@pytest.fixture
def network_config():
    """Creates a deterministic PreferencesNetworkConfig with zero dropout for tests."""
    return PreferencesNetworkConfig(
        in_features=len(FEATURE_NAMES),
        hidden_dim=16,
        dropout=0.0,
    )


class TestPreferencesNetwork:
    def test_init_sets_eval_mode_and_architecture_shapes(self, network_config):
        """Initializes network in eval mode with expected MLP and skip layer dimensions."""
        model = PreferencesNetwork(network_config)

        assert model.training is False
        assert model.config is network_config
        assert model.mlp[0].in_features == len(FEATURE_NAMES)
        assert model.mlp[0].out_features == 16
        assert model.mlp[0].bias is not None
        assert model.mlp[3].in_features == 16
        assert model.mlp[3].out_features == 1
        assert model.mlp[3].bias is None
        assert model.skip.in_features == len(FEATURE_NAMES)
        assert model.skip.out_features == 1
        assert model.skip.bias is not None

    def test_forward_returns_expected_shapes_for_batch_and_single_input(self, network_config):
        """Computes 1D score output for batched [B, F] inputs and scalar shape for [F] inputs."""
        model = PreferencesNetwork(network_config)
        batch_x = torch.randn(4, len(FEATURE_NAMES), dtype=torch.float32)
        single_x = torch.randn(len(FEATURE_NAMES), dtype=torch.float32)

        batch_scores = model(batch_x)
        single_score = model(single_x)

        assert batch_scores.shape == (4,)
        assert single_score.shape == ()
        assert torch.isfinite(batch_scores).all()
        assert torch.isfinite(single_score)

    def test_user_bias_aliases_skip_bias(self, network_config):
        """Exposes skip.bias through user_bias property and reflects mutations."""
        model = PreferencesNetwork(network_config)

        assert model.user_bias is model.skip.bias

        with torch.no_grad():
            model.user_bias.fill_(2.5)

        x = torch.zeros(2, len(FEATURE_NAMES), dtype=torch.float32)
        with torch.no_grad():
            for layer in model.mlp:
                if hasattr(layer, "bias") and layer.bias is not None:
                    layer.bias.zero_()
            model.skip.weight.zero_()

        scores = model(x)
        assert torch.allclose(scores, torch.full((2,), 2.5))


class TestAttributesToTensor:
    def test_returns_empty_tensor_with_expected_feature_width(self):
        """Returns an empty [0, len(FEATURE_NAMES)] tensor when input is empty."""
        tensor = attributes_to_tensor([])

        assert tensor.shape == (0, len(FEATURE_NAMES))
        assert tensor.dtype == torch.float32

    def test_stacks_route_attributes_in_feature_order(self):
        """Stacks RouteAttributes.to_array() outputs into a [N, F] tensor with requested dtype."""
        values = np.arange(len(FEATURE_NAMES), dtype=np.float32)
        item_a = MagicMock(spec=RouteAttributes)
        item_a.to_array.return_value = values
        item_b = MagicMock(spec=RouteAttributes)
        item_b.to_array.return_value = values * 2.0

        tensor = attributes_to_tensor([item_a, item_b], dtype=torch.float64)

        assert tensor.shape == (2, len(FEATURE_NAMES))
        assert tensor.dtype == torch.float64
        assert torch.allclose(tensor[0], torch.from_numpy(values).to(torch.float64))
        assert torch.allclose(tensor[1], torch.from_numpy(values * 2.0).to(torch.float64))


class TestCloneStateDictCpu:
    def test_clones_and_detaches_model_parameters_on_cpu(self, network_config):
        """Returns detached CPU clones that do not alias or mutate model weights."""
        model = PreferencesNetwork(network_config)
        original_bias = model.skip.bias.detach().clone()

        cloned = clone_state_dict_cpu(model)

        assert set(cloned.keys()) == set(model.state_dict().keys())
        for key, tensor in cloned.items():
            assert tensor.device.type == "cpu"
            assert tensor.requires_grad is False
            assert tensor is not model.state_dict()[key]

        cloned["skip.bias"].zero_()
        assert torch.equal(model.skip.bias.detach(), original_bias)
