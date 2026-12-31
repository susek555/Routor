from dataclasses import dataclass, field


@dataclass(frozen=True)
class WalkerParams:
    """Hyperparameters configuring ant traversal, corridor sensitivities, and limits."""

    alpha: float
    beta: float

    # Spatial corridor distance boundaries
    hard_proximity_dist_meters: float = 25.0
    soft_proximity_dist_meters: float = 40.0

    # Approach zone around stage checkpoints
    approach_zone_radius_meters: float = 100.0

    # Penalties and probability floors
    soft_corridor_eta_penalty: float = 0.25
    min_probability_epsilon: float = 1e-9

    # Step limit scaling
    step_limit_node_multiplier: int = 2
    min_step_limit_floor: int = 80

    # Trajectory history offsets
    min_history_for_proximity: int = 3
    history_recency_exclusion_offset: int = 3
