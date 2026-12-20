from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np


class RouteFeature(StrEnum):
    DIST_ERR_REL = "dist_err_rel"
    SHARE_PATH_TRACK = "share_path_track"
    SHARE_QUIET_STREET = "share_quiet_street"
    SHARE_ROAD = "share_road"
    SHARE_STEPS = "share_steps"
    ELEVATION_GAIN_PER_KM = "elevation_gain_per_km"
    MAX_GRADE_ABS = "max_grade_abs"
    TURN_RAD_PER_KM = "turn_rad_per_km"
    OVERLAP_RATIO = "overlap_ratio"
    MEAN_NODE_DEGREE = "mean_node_degree"
    LOOP_AREA_PER_KM = "loop_area_per_km"
    LOOP_COMPACTNESS = "loop_compactness"


FEATURE_NAMES: tuple[str, ...] = tuple(f.value for f in RouteFeature)


@dataclass
class RouteAttributes:
    """Structured feature representation of a route."""

    dist_err_rel: float = 0.0
    share_path_track: float = 0.0
    share_quiet_street: float = 0.0
    share_road: float = 0.0
    share_steps: float = 0.0
    elevation_gain_per_km: float = 0.0
    max_grade_abs: float = 0.0
    turn_rad_per_km: float = 0.0
    overlap_ratio: float = 0.0
    mean_node_degree: float = 0.0
    loop_area_per_km: float = 0.0
    loop_compactness: float = 0.0

    raw: dict[str, float] = field(default_factory=dict, repr=False)

    @classmethod
    def from_raw_dict(cls, raw_values: dict[str, float]) -> "RouteAttributes":
        sanitized = {name: float(raw_values.get(name, 0.0)) for name in FEATURE_NAMES}
        return cls(**sanitized, raw=sanitized)

    def to_dict(self) -> dict[str, float]:
        return {name: float(getattr(self, name)) for name in FEATURE_NAMES}

    def to_array(self) -> np.ndarray:
        return np.array([getattr(self, name) for name in FEATURE_NAMES], dtype=np.float32)

    def to_raw_array(self) -> np.ndarray:
        return np.array([self.raw.get(name, 0.0) for name in FEATURE_NAMES], dtype=np.float32)

    def to_feature_dict(self) -> dict[str, float]:
        """Return canonical feature mapping without None values."""
        result: dict[str, float] = {}
        for feature in RouteFeature:
            val = getattr(self, feature.value, None)
            if val is not None:
                result[feature.value] = float(val)
        return result
