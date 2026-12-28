from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.generate_routes.data.route_attributes import RouteAttributes


@dataclass(frozen=True)
class FeatureBound:
    p_low: float
    p_high: float
    log1p: bool = False

    def normalize_value(self, value: float, clip: bool = True) -> float:
        if math.isnan(value) or math.isinf(value):
            return 0.0

        val = math.log1p(max(0.0, value)) if self.log1p else value
        span = self.p_high - self.p_low
        if abs(span) < 1e-12:  # noqa: PLR2004
            scaled = 0.5
        else:
            scaled = (val - self.p_low) / span

        if clip:
            return max(0.0, min(1.0, scaled))
        return scaled


class FeatureNormalizer:
    """Quantile + optional log1p normalizer mapping features into [0.0, 1.0]."""

    def __init__(
        self,
        bounds: Mapping[str, FeatureBound],
        clip: bool = True,
        missing_value: float = 0.0,
    ) -> None:
        self.bounds: dict[str, FeatureBound] = dict(bounds)
        self.clip = clip
        self.missing_value = missing_value

    @classmethod
    def from_json_file(cls, path: Path, clip: bool = True) -> FeatureNormalizer:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(raw, clip=clip)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Mapping[str, Any]], clip: bool = True) -> FeatureNormalizer:
        bounds: dict[str, FeatureBound] = {}
        for feature_name, spec in raw.items():
            bounds[feature_name] = FeatureBound(
                p_low=float(spec["p_low"]),
                p_high=float(spec["p_high"]),
                log1p=bool(spec.get("log1p", False)),
            )
        return cls(bounds=bounds, clip=clip)

    def to_dict(self) -> dict[str, dict[str, float | bool]]:
        return {
            name: {
                "p_low": bound.p_low,
                "p_high": bound.p_high,
                "log1p": bound.log1p,
            }
            for name, bound in self.bounds.items()
        }

    def normalize_dict(self, raw_metrics: Mapping[str, float]) -> dict[str, float]:
        normalized: dict[str, float] = {}
        for name, value in raw_metrics.items():
            bound = self.bounds.get(name)
            if bound is None:
                normalized[name] = float(value)
                continue
            normalized[name] = bound.normalize_value(float(value), clip=self.clip)
        return normalized

    def normalize_attributes(self, attributes: RouteAttributes) -> RouteAttributes:
        raw_dict = attributes.to_dict() if hasattr(attributes, "to_dict") else dict(attributes.__dict__)
        norm_dict = self.normalize_dict(raw_dict)
        return RouteAttributes.from_raw_dict(norm_dict)

    def normalize_dataframe(
        self,
        df: pd.DataFrame,
        feature_cols: list[str],
        clip: bool | None = None,
    ) -> pd.DataFrame:
        use_clip = self.clip if clip is None else clip
        out = df.copy()
        for col in feature_cols:
            bound = self.bounds.get(col)
            if bound is None:
                continue
            series = out[col].astype(float).fillna(self.missing_value)
            if bound.log1p:
                series = np.log1p(series.clip(lower=0.0))
            span = bound.p_high - bound.p_low
            if abs(span) < 1e-12:  # noqa: PLR2004
                scaled = pd.Series(0.5, index=df.index, dtype=float)
            else:
                scaled = (series - bound.p_low) / span
            out[col] = scaled.clip(0.0, 1.0) if use_clip else scaled
        return out
