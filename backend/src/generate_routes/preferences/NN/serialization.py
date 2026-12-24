from __future__ import annotations

import io

import torch


def clone_state_dict(state_dict: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
    """Clones state_dict tensors onto CPU."""
    return {k: v.detach().cpu().clone() for k, v in state_dict.items()}


def serialize_state_dict(state_dict: dict[str, torch.Tensor]) -> bytes:
    """Serializes a CPU state_dict into bytes."""
    cpu_state = clone_state_dict(state_dict)
    buffer = io.BytesIO()
    torch.save(cpu_state, buffer)
    return buffer.getvalue()


def deserialize_state_dict(blob: bytes) -> dict[str, torch.Tensor]:
    """Deserializes bytes into a CPU state_dict."""
    buffer = io.BytesIO(blob)
    state_dict = torch.load(buffer, map_location="cpu", weights_only=True)
    if not isinstance(state_dict, dict):
        raise ValueError("Invalid serialized state_dict: expected dict")
    return clone_state_dict(state_dict)
