from __future__ import annotations

import io
from collections.abc import Mapping
from typing import Any

import torch


def extract_state_dict(payload: Any) -> dict[str, torch.Tensor]:
    """Extracts a tensor state_dict from a checkpoint or metadata dictionary."""
    if not isinstance(payload, Mapping):
        raise ValueError(f"Invalid state_dict payload: expected mapping, got {type(payload).__name__}")

    for nested_key in ("state_dict", "model_state_dict"):
        nested = payload.get(nested_key)
        if isinstance(nested, Mapping):
            return clone_state_dict(nested)

    tensors_only = {str(key): value for key, value in payload.items() if isinstance(value, torch.Tensor)}
    if not tensors_only:
        raise ValueError("Checkpoint mapping does not contain any torch.Tensor entries")
    return tensors_only


def clone_state_dict(state_dict: Mapping[str, Any]) -> dict[str, torch.Tensor]:
    """Clones state_dict tensors onto CPU."""
    cloned: dict[str, torch.Tensor] = {}
    for key, value in state_dict.items():
        if not isinstance(value, torch.Tensor):
            raise TypeError(f"Expected torch.Tensor for key '{key}', got {type(value).__name__}")
        cloned[str(key)] = value.detach().cpu().clone()
    return cloned


def serialize_state_dict(state_dict: Mapping[str, torch.Tensor]) -> bytes:
    """Serializes a CPU state_dict into bytes."""
    cpu_state = clone_state_dict(state_dict)
    buffer = io.BytesIO()
    torch.save(cpu_state, buffer)
    return buffer.getvalue()


def deserialize_state_dict(blob: bytes) -> dict[str, torch.Tensor]:
    """Deserializes bytes into a CPU state_dict."""
    buffer = io.BytesIO(blob)
    payload = torch.load(buffer, map_location="cpu", weights_only=True)
    return extract_state_dict(payload)
