import json
import math
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest
from src.generate_routes.data.route_attributes import RouteAttributes
from src.generate_routes.preferences.normalizer import FeatureBound, FeatureNormalizer


class TestFeatureBound:
    def test_normalize_value_linear_and_clipping(self):
        """Scales linear values into [0, 1] and clamps outside bounds when clip=True."""
        bound = FeatureBound(p_low=10.0, p_high=30.0, log1p=False)

        assert bound.normalize_value(10.0) == pytest.approx(0.0)
        assert bound.normalize_value(20.0) == pytest.approx(0.5)
        assert bound.normalize_value(30.0) == pytest.approx(1.0)
        assert bound.normalize_value(50.0, clip=True) == pytest.approx(1.0)
        assert bound.normalize_value(-5.0, clip=True) == pytest.approx(0.0)

    def test_normalize_value_without_clip_allows_out_of_range(self):
        """Returns unclipped scaled values when clip=False."""
        bound = FeatureBound(p_low=0.0, p_high=10.0, log1p=False)

        assert bound.normalize_value(15.0, clip=False) == pytest.approx(1.5)
        assert bound.normalize_value(-2.0, clip=False) == pytest.approx(-0.2)

    def test_normalize_value_with_log1p_clamps_negative_input(self):
        """Applies log1p to non-negative values and clamps negative inputs to 0 before log1p."""
        bound = FeatureBound(p_low=0.0, p_high=math.log1p(100.0), log1p=True)

        assert bound.normalize_value(0.0) == pytest.approx(0.0)
        assert bound.normalize_value(-10.0) == pytest.approx(0.0)
        assert bound.normalize_value(100.0) == pytest.approx(1.0)

    def test_normalize_value_degenerate_span_returns_half(self):
        """Returns 0.5 when p_high and p_low are effectively equal."""
        bound = FeatureBound(p_low=5.0, p_high=5.0 + 1e-13)

        assert bound.normalize_value(123.0) == pytest.approx(0.5)

    @pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
    def test_normalize_value_non_finite_returns_zero(self, bad_value):
        """Returns 0.0 for NaN or infinite inputs."""
        bound = FeatureBound(p_low=0.0, p_high=10.0)

        assert bound.normalize_value(bad_value) == pytest.approx(0.0)


class TestFeatureNormalizerSerialization:
    def test_from_dict_and_to_dict_roundtrip(self):
        """Preserves bounds and log1p flags across dict serialization."""
        payload = {
            "dist_err_rel": {"p_low": 0.0, "p_high": 0.5},
            "elevation_gain_per_km": {"p_low": 1.0, "p_high": 5.0, "log1p": True},
        }

        normalizer = FeatureNormalizer.from_dict(payload, clip=False)

        assert normalizer.clip is False
        assert normalizer.bounds["dist_err_rel"].log1p is False
        assert normalizer.bounds["elevation_gain_per_km"].log1p is True
        assert normalizer.to_dict() == {
            "dist_err_rel": {"p_low": 0.0, "p_high": 0.5, "log1p": False},
            "elevation_gain_per_km": {"p_low": 1.0, "p_high": 5.0, "log1p": True},
        }

    def test_from_json_file_loads_utf8_bounds(self, tmp_path):
        """Loads FeatureNormalizer configuration from a JSON file."""
        config_path = tmp_path / "bounds.json"
        config_path.write_text(
            json.dumps({"share_road": {"p_low": 0.0, "p_high": 1.0, "log1p": False}}),
            encoding="utf-8",
        )

        normalizer = FeatureNormalizer.from_json_file(config_path, clip=True)

        assert "share_road" in normalizer.bounds
        assert normalizer.normalize_dict({"share_road": 0.25}) == {"share_road": pytest.approx(0.25)}


class TestFeatureNormalizerTransforms:
    def test_normalize_dict_keeps_unknown_keys_and_normalizes_known(self):
        """Normalizes configured features and passes through unconfigured keys as floats."""
        normalizer = FeatureNormalizer(
            bounds={"a": FeatureBound(p_low=0.0, p_high=10.0)},
            clip=True,
        )

        result = normalizer.normalize_dict({"a": 5, "unknown": 42})

        assert result["a"] == pytest.approx(0.5)
        assert result["unknown"] == pytest.approx(42.0)

    def test_normalize_attributes_uses_to_dict_when_available(self, monkeypatch):
        """Normalizes RouteAttributes via to_dict and reconstructs with from_raw_dict."""
        normalizer = FeatureNormalizer(bounds={"a": FeatureBound(p_low=0.0, p_high=10.0)})
        attrs = MagicMock()
        attrs.to_dict.return_value = {"a": 5.0}

        sentinel = MagicMock(spec=RouteAttributes)
        from_raw_mock = MagicMock(return_value=sentinel)
        monkeypatch.setattr(RouteAttributes, "from_raw_dict", from_raw_mock)

        result = normalizer.normalize_attributes(attrs)

        assert result is sentinel
        attrs.to_dict.assert_called_once_with()
        from_raw_mock.assert_called_once_with({"a": 0.5})

    def test_normalize_attributes_falls_back_to_dict_attr(self, monkeypatch):
        """Falls back to __dict__ when RouteAttributes does not implement to_dict."""
        normalizer = FeatureNormalizer(bounds={"a": FeatureBound(p_low=0.0, p_high=20.0)})

        class PlainAttrs:
            def __init__(self):
                self.a = 10.0

        sentinel = MagicMock(spec=RouteAttributes)
        from_raw_mock = MagicMock(return_value=sentinel)
        monkeypatch.setattr(RouteAttributes, "from_raw_dict", from_raw_mock)

        result = normalizer.normalize_attributes(PlainAttrs())

        assert result is sentinel
        from_raw_mock.assert_called_once_with({"a": 0.5})

    def test_normalize_dataframe_handles_log1p_missing_values_and_clip_override(self):
        """Normalizes specified DataFrame columns without mutating the input DataFrame."""
        normalizer = FeatureNormalizer(
            bounds={
                "lin": FeatureBound(p_low=0.0, p_high=10.0, log1p=False),
                "log": FeatureBound(p_low=0.0, p_high=math.log1p(10.0), log1p=True),
                "flat": FeatureBound(p_low=2.0, p_high=2.0, log1p=False),
            },
            clip=True,
            missing_value=5.0,
        )
        df = pd.DataFrame(
            {
                "lin": [15.0, np.nan],
                "log": [10.0, 0.0],
                "flat": [1.0, 9.0],
                "extra": [100.0, 200.0],
            }
        )

        out = normalizer.normalize_dataframe(df, ["lin", "log", "flat", "missing_col"], clip=False)

        assert df["lin"].iloc[0] == pytest.approx(15.0)
        assert out["lin"].iloc[0] == pytest.approx(1.5)
        assert out["lin"].iloc[1] == pytest.approx(0.5)
        assert out["log"].iloc[0] == pytest.approx(1.0)
        assert out["log"].iloc[1] == pytest.approx(0.0)
        assert out["flat"].iloc[0] == pytest.approx(0.5)
        assert out["flat"].iloc[1] == pytest.approx(0.5)
        assert out["extra"].tolist() == [100.0, 200.0]
