from dataclasses import dataclass, field

# TODO: values to be revisited after analyzing the distribution of features in the training dataset

def _default_norm_caps() -> dict[str, float]:
    return {
        "dist_err_rel": 0.50,
        "elevation_gain_per_km": 80.0,
        "abs_grade_mean": 0.10,
        "max_grade_abs": 0.15,
        "turn_rad_per_km": 12.0,
        "overlap_ratio": 0.25,
        "hw_changes_per_km": 8.0,
        "loop_area_per_km": 2.0,
        "loop_compactness": 1.0,
    }


@dataclass(frozen=True)
class VectorizerParams:
    """Configuration parameters for the route vectorizer."""

    slope_window_meters: float = 50.0
    slope_percentile: float = 95.0
    min_window_sample_ratio: float = 0.4
    min_window_length_meters: float = 10.0

    steps_boost_scale: float = 5.0
    steps_boost_power: float = 0.65

    degree_min: float = 2.0
    degree_max: float = 4.0

    corridor_threshold_meters: float = 25.0
    min_path_separation_meters: float = 150.0
    start_finish_exclusion_meters: float = 150.0
    antiparallel_min_rad: float = 2.356194490192345
    max_perpendicular_deviation_rad: float = 0.5235987755982988

    meters_per_km: float = 1000.0
    m2_per_km2: float = 1_000_000.0
    eps: float = 1e-6

    norm_caps: dict[str, float] = field(default_factory=_default_norm_caps)
