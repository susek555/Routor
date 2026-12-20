from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import torch
from torch import nn

from src.generate_routes.data.route_attributes import FEATURE_NAMES, RouteAttributes
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig


class PreferencesNetwork(nn.Module):
    """MLP (12 -> 16 -> SiLU -> Dropout -> 1, bias=False) + parallel skip (12 -> 1)."""

    def __init__(self, config: PreferencesNetworkConfig) -> None:
        super().__init__()
        self.config = config
        in_f = self.config.in_features
        hid = self.config.hidden_dim

        self.mlp = nn.Sequential(
            nn.Linear(in_f, hid, bias=True),
            nn.SiLU(),
            nn.Dropout(p=self.config.dropout),
            nn.Linear(hid, 1, bias=False),
        )
        self.skip = nn.Linear(in_f, 1, bias=True)
        self.eval()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        score = self.mlp(x) + self.skip(x)
        return score.squeeze(-1)

    @property
    def user_bias(self) -> torch.Tensor:
        return self.skip.bias


def attributes_to_tensor(
    items: Iterable[RouteAttributes],
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Stack a sequence of RouteAttributes into a [N, 12] tensor in FEATURE_NAMES order."""
    arrays = [item.to_array() for item in items]
    if not arrays:
        return torch.empty((0, len(FEATURE_NAMES)), dtype=dtype)
    stacked = np.stack(arrays, axis=0)
    return torch.from_numpy(stacked).to(dtype=dtype)


def clone_state_dict_cpu(model: nn.Module) -> dict[str, torch.Tensor]:
    return {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
