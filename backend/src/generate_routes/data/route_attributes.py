from dataclasses import dataclass, field

import numpy as np

FEATURE_NAMES: tuple[str, ...] = (
    "dist_err_rel",
    "share_path_track",
    "share_quiet_street",
    "share_road",
    "share_steps",
    "elevation_gain_per_km",
    "abs_grade_mean",
    "max_grade_abs",
    "turn_rad_per_km",
    "overlap_ratio",
    "mean_node_degree",
    "hw_changes_per_km",
    "loop_area_per_km",
    "loop_compactness",
)


@dataclass
class RouteAttributes:
    """Structured feature representation of a route."""

    dist_err_rel: float = 0.0
    share_path_track: float = 0.0
    share_quiet_street: float = 0.0
    share_road: float = 0.0
    share_steps: float = 0.0
    elevation_gain_per_km: float = 0.0
    abs_grade_mean: float = 0.0
    max_grade_abs: float = 0.0
    turn_rad_per_km: float = 0.0
    overlap_ratio: float = 0.0
    mean_node_degree: float = 0.0
    hw_changes_per_km: float = 0.0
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
