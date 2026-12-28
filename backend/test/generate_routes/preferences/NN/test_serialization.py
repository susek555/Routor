import io
from unittest.mock import patch

import pytest
import src.generate_routes.preferences.NN.serialization as state_utils
import torch
from src.generate_routes.preferences.NN.serialization import (
    clone_state_dict,
    deserialize_state_dict,
    extract_state_dict,
    serialize_state_dict,
)

STATE_UTILS_MODULE_PATH = state_utils.__name__


class TestExtractStateDict:
    def test_extracts_nested_state_dict_or_model_state_dict(self):
        """Extracts and clones tensors from nested state_dict or model_state_dict keys."""
        src_tensor = torch.tensor([1.0, 2.0], requires_grad=True)
        payload = {"epoch": 3, "state_dict": {"weight": src_tensor, "bias": torch.tensor([0.5])}}

        extracted = extract_state_dict(payload)

        assert set(extracted.keys()) == {"weight", "bias"}
        assert torch.equal(extracted["weight"], torch.tensor([1.0, 2.0]))
        assert extracted["weight"].requires_grad is False
        assert extracted["weight"] is not src_tensor

        model_payload = {"model_state_dict": {"w": torch.tensor([3.0])}}
        extracted_model = extract_state_dict(model_payload)
        assert torch.equal(extracted_model["w"], torch.tensor([3.0]))

    def test_extracts_top_level_tensors_and_stringifies_keys(self):
        """Extracts top-level tensor entries when no nested state_dict key is present."""
        payload = {1: torch.tensor([4.0]), "meta": "ignored"}

        extracted = extract_state_dict(payload)

        assert list(extracted.keys()) == ["1"]
        assert torch.equal(extracted["1"], torch.tensor([4.0]))

    def test_raises_for_non_mapping_or_empty_tensor_payload(self):
        """Raises ValueError for invalid payload types or mappings without tensors."""
        with pytest.raises(ValueError, match="expected mapping"):
            extract_state_dict(["not", "a", "mapping"])

        with pytest.raises(ValueError, match="does not contain any torch.Tensor"):
            extract_state_dict({"epoch": 1, "optimizer": "adam"})


class TestCloneStateDict:
    def test_clones_and_detaches_tensors_to_cpu(self):
        """Clones tensors onto CPU, detaches autograd graph, and leaves originals intact."""
        original = torch.tensor([1.0, -2.0], requires_grad=True)
        state = {"layer.weight": original}

        cloned = clone_state_dict(state)

        assert cloned["layer.weight"].device.type == "cpu"
        assert cloned["layer.weight"].requires_grad is False
        assert cloned["layer.weight"] is not original
        cloned["layer.weight"].zero_()
        assert torch.equal(original.detach(), torch.tensor([1.0, -2.0]))

    def test_raises_type_error_for_non_tensor_value(self):
        """Raises TypeError when any entry in state_dict is not a torch.Tensor."""
        with pytest.raises(TypeError, match="Expected torch.Tensor for key 'bad'"):
            clone_state_dict({"bad": [1.0, 2.0]})


class TestSerializeAndDeserializeStateDict:
    def test_roundtrip_preserves_tensors_and_dtypes(self):
        """Serializes and deserializes state_dict bytes preserving names, shapes, and values."""
        state = {
            "weight": torch.tensor([[1.5, -2.5], [0.0, 4.0]], dtype=torch.float32),
            "counts": torch.tensor([1, 2, 3], dtype=torch.int64),
        }

        blob = serialize_state_dict(state)
        restored = deserialize_state_dict(blob)

        assert isinstance(blob, bytes)
        assert set(restored.keys()) == {"weight", "counts"}
        assert restored["weight"].dtype == torch.float32
        assert restored["counts"].dtype == torch.int64
        assert torch.allclose(restored["weight"], state["weight"])
        assert torch.equal(restored["counts"], state["counts"])

    def test_deserialize_uses_weights_only_and_cpu_map_location(self):
        """Passes map_location='cpu' and weights_only=True to torch.load."""
        expected_state = {"w": torch.tensor([1.0])}
        buffer = io.BytesIO()
        torch.save(expected_state, buffer)
        blob = buffer.getvalue()

        with patch(f"{STATE_UTILS_MODULE_PATH}.torch.load", return_value=expected_state) as mock_load:
            restored = deserialize_state_dict(blob)

        assert torch.equal(restored["w"], expected_state["w"])
        mock_load.assert_called_once()
        _, kwargs = mock_load.call_args
        assert kwargs["map_location"] == "cpu"
        assert kwargs["weights_only"] is True