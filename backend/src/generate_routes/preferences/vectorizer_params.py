from dataclasses import dataclass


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
