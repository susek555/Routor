from __future__ import annotations

import numpy as np
import torch

from src.generate_routes.data.generated_route_variant import GeneratedRouteVariant  # adjust to actual module path
from src.generate_routes.data.route_attributes import FEATURE_NAMES
from src.generate_routes.preferences.NN.network import PreferencesNetwork


class RouteRanker:
    """Inference service for scoring generated route variants."""

    BATCH_SIZE: int = 64

    def _build_feature_matrix(
        self,
        model: PreferencesNetwork,
        variants: list[GeneratedRouteVariant],
    ) -> np.ndarray:
        feature_cols = tuple(model.config.feature_cols) or FEATURE_NAMES
        expected_dim = len(feature_cols)

        vectors: list[np.ndarray] = []
        for variant in variants:
            arr = variant.attributes.to_array().astype(np.float32, copy=False).reshape(-1)
            if arr.shape[0] != expected_dim:
                raise ValueError(
                    f"Feature dim mismatch for variant_index={variant.variant_index}: "
                    f"expected {expected_dim}, got {arr.shape[0]}"
                )
            vectors.append(arr)

        return np.stack(vectors, axis=0)

    def score(
        self,
        model: PreferencesNetwork,
        variants: list[GeneratedRouteVariant],
    ) -> list[float]:
        """Score generated route variants in eval mode without gradients."""
        if not variants:
            return []

        x_all = self._build_feature_matrix(model, variants)
        device = torch.device("cpu")

        was_training = model.training
        model.to(device)
        model.eval()

        scores: list[np.ndarray] = []
        try:
            with torch.no_grad():
                for start in range(0, x_all.shape[0], self.BATCH_SIZE):
                    batch = torch.from_numpy(x_all[start : start + self.BATCH_SIZE]).to(
                        device=device,
                        dtype=torch.float32,
                    )
                    out = model(batch).detach().cpu().numpy().astype(np.float64).reshape(-1)
                    scores.append(out)
        finally:
            if was_training:
                model.train()

        merged = np.concatenate(scores, axis=0)
        return [float(val) for val in merged]
