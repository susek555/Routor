import argparse
from pathlib import Path
import numpy as np
import pandas as pd

META_COLS = {
    "location_name",
    "terrain_type",
    "target_distance_m",
    "actual_distance_m",
    "variant_idx",
    "fitness",
}

# Shared baseline loop-quality weights for archetypes 1..8:
# - dist_err_rel (-), overlap_ratio (-), loop_area_per_km (+), loop_compactness (+)
LOOP_QUALITY_WEIGHTS: dict[str, float] = {
    "dist_err_rel": -1.3,
    "overlap_ratio": -1.1,
    "loop_area_per_km": 0.7,
    "loop_compactness": 0.7,
}

# 4 opposing pairs (archetype + counter-archetype) across the 8 terrain/movement features
ARCHETYPE_WEIGHTS: dict[str, dict[str, float]] = {
    # 1A vs 1B: trail/nature vs road/asphalt
    "trail_nature": {
        "share_path_track": 1.8,
        "share_road": -1.6,
        "share_quiet_street": -0.6,
        "elevation_gain_per_km": 0.6,
        "max_grade_abs": 0.3,
    },
    "road_asphalt": {
        "share_road": 1.8,
        "share_quiet_street": 1.0,
        "share_path_track": -1.7,
        "share_steps": -0.8,
    },
    # 2A vs 2B: climbs/hills vs flat cruiser
    "hill_climber": {
        "elevation_gain_per_km": 1.9,
        "max_grade_abs": 1.4,
        "share_steps": 0.5,
        "share_road": -0.8,
    },
    "flat_cruiser": {
        "elevation_gain_per_km": -1.9,
        "max_grade_abs": -1.4,
        "share_steps": -0.8,
        "share_quiet_street": 0.4,
    },
    # 3A vs 3B: twisty/technical vs straight/smooth flow
    "twisty_technical": {
        "turn_rad_per_km": 1.8,
        "mean_node_degree": 1.0,
        "share_steps": 0.6,
        "share_road": -0.8,
    },
    "straight_flow": {
        "turn_rad_per_km": -1.8,
        "mean_node_degree": -1.0,
        "share_steps": -0.6,
        "share_quiet_street": 0.4,
    },
    # 4A vs 4B: quiet residential streets vs dense urban grid/steps
    "quiet_neighborhood": {
        "share_quiet_street": 1.8,
        "share_path_track": 0.5,
        "share_road": -1.5,
        "share_steps": -0.9,
        "max_grade_abs": -0.5,
    },
    "urban_grid_explorer": {
        "mean_node_degree": 1.5,
        "share_steps": 1.3,
        "turn_rad_per_km": 0.8,
        "share_road": 0.7,
        "share_quiet_street": -1.4,
    },
}

# 9th archetype: anti-quality loop anchor (neutral to terrain/movement features)
ANTI_QUALITY_WEIGHTS: dict[str, float] = {
    "dist_err_rel": 1.8,
    "overlap_ratio": 1.6,
    "loop_area_per_km": -1.1,
    "loop_compactness": -1.1,
}


def _zscore(arr: np.ndarray) -> np.ndarray:
    std = float(np.std(arr))
    if std < 1e-9:
        return np.zeros_like(arr)
    return (arr - float(np.mean(arr))) / std


def score_routes(
    norm_df: pd.DataFrame,
    feature_cols: list[str],
    arch_share: float = 0.78,
    center: float = 3.62,
    slope: float = 1.62,
    noise_std: float = 0.25,
    seed: int = 42,
) -> pd.DataFrame:
    X = norm_df[feature_cols].astype(float).clip(0.0, 1.0).to_numpy()
    centered = X * 2.0 - 1.0
    rng = np.random.default_rng(seed)
    ratings_int = pd.DataFrame(index=norm_df.index)

    qual_vec = np.array([LOOP_QUALITY_WEIGHTS.get(c, 0.0) for c in feature_cols], dtype=float)
    qual_z = _zscore(X @ qual_vec)

    qual_share = 1.0 - arch_share
    for arch_name, custom in ARCHETYPE_WEIGHTS.items():
        arch_vec = np.array([custom.get(c, 0.0) for c in feature_cols], dtype=float)
        arch_z = _zscore(X @ arch_vec)

        raw_mix = arch_share * arch_z + qual_share * qual_z + rng.normal(0.0, noise_std, size=len(norm_df))
        z = _zscore(raw_mix)

        # Brak sigmoidu/tanh: skrajne oceny (1 i 5) nie są zgniatane do środka,
        # a center > 3.5 przesuwa rozkład w stronę piątek przy zachowaniu jedynek.
        rating = center + slope * z
        ratings_int[arch_name] = np.rint(np.clip(rating, 1.0, 5.0)).astype(int)

    anti_vec = np.array([ANTI_QUALITY_WEIGHTS.get(c, 0.0) for c in feature_cols], dtype=float)
    max_possible = float(np.sum(np.abs(anti_vec)))
    denom = max(max_possible * 0.40, 1e-9)
    raw_anti = (centered @ anti_vec) / denom
    shaped_anti = np.tanh(raw_anti * 1.15)
    rating_anti = 3.0 - 0.10 + 2.15 * shaped_anti + rng.normal(0.0, 0.15, size=len(norm_df))
    ratings_int["chaos_sloppy_loop"] = np.rint(np.clip(rating_anti, 1.0, 5.0)).astype(int)

    return ratings_int


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate synthetic 1-5 ratings for 9 archetypes from [0, 1] normalized features."
    )
    parser.add_argument(
        "input_csv",
        nargs="?",
        type=Path,
        default=Path("route_feature_vectors_2.csv"),
        help="Input CSV file with features normalized to [0, 1]",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("route_ratings_1_5_9archetypes.csv"),
        help="Output CSV file with integer 1-5 ratings",
    )
    parser.add_argument(
        "--arch-share",
        type=float,
        default=0.78,
        help="Weight share of archetype terrain preferences vs loop quality (0..1)",
    )
    parser.add_argument(
        "--center",
        type=float,
        default=3.62,
        help="Center of the linear rating scale before rounding/clipping",
    )
    parser.add_argument(
        "--slope",
        type=float,
        default=1.62,
        help="Slope applied to standardized combined score z",
    )
    parser.add_argument(
        "--noise-std",
        type=float,
        default=0.25,
        help="Gaussian noise standard deviation added before re-standardizing",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random number generator seed")
    args = parser.parse_args()

    df = pd.read_csv(args.input_csv)
    feature_cols = [c for c in df.columns if c not in META_COLS]
    if len(feature_cols) != 12:
        raise ValueError(f"Expected 12 features, found {len(feature_cols)}: {feature_cols}")

    scores = score_routes(
        df,
        feature_cols,
        arch_share=args.arch_share,
        center=args.center,
        slope=args.slope,
        noise_std=args.noise_std,
        seed=args.seed,
    )
    meta_present = [c for c in df.columns if c in META_COLS]
    out = pd.concat([df[meta_present], scores], axis=1)
    out.to_csv(args.output, index=False)

    print(f"Saved ratings to {args.output} ({len(out)} rows)\n")
    dist = pd.DataFrame(
        {col: scores[col].value_counts().reindex([1, 2, 3, 4, 5], fill_value=0) for col in scores.columns}
    )
    dist.loc["mean"] = scores.mean().round(2)
    print(dist.to_string())


if __name__ == "__main__":
    main()
