from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ARCHETYPE_COLS = [
    "trail_nature",
    "road_asphalt",
    "hill_climber",
    "flat_cruiser",
    "twisty_technical",
    "straight_flow",
    "quiet_neighborhood",
    "urban_grid_explorer",
    "chaos_sloppy_loop",
]


@dataclass(frozen=True)
class SplitDatasets:
    train: pd.DataFrame
    val: pd.DataFrame
    test: pd.DataFrame
    route_splits: dict[str, list[int]]


def _stratified_route_split(
    meta_df: pd.DataFrame,
    ratings_df: pd.DataFrame,
    ratios: tuple[float, float, float] = (0.70, 0.20, 0.10),
    seed: int = 42,
) -> dict[str, list[int]]:
    assert np.isclose(sum(ratios), 1.0), f"Split ratios must sum to 1.0, got {ratios}"
    rng = np.random.default_rng(seed)

    strata = (
        meta_df["terrain_type"].astype(str)
        if "terrain_type" in meta_df.columns
        else pd.Series("all", index=meta_df.index)
    )
    mean_rating = ratings_df.mean(axis=1)
    rating_bins = pd.qcut(mean_rating, q=min(3, len(mean_rating)), labels=False, duplicates="drop")
    strata_key = strata + "_" + rating_bins.astype(str)

    train_idx: list[int] = []
    val_idx: list[int] = []
    test_idx: list[int] = []

    for _, group in meta_df.groupby(strata_key, sort=True):
        idx = group.index.to_numpy().copy()
        rng.shuffle(idx)
        n = len(idx)
        n_train = int(round(n * ratios[0]))
        n_val = int(round(n * ratios[1]))
        if n_train + n_val > n:
            n_train = max(0, n - n_val)

        train_idx.extend(idx[:n_train].tolist())
        val_idx.extend(idx[n_train : n_train + n_val].tolist())
        test_idx.extend(idx[n_train + n_val :].tolist())

    return {
        "train": sorted(train_idx),
        "val": sorted(val_idx),
        "test": sorted(test_idx),
    }


def _melt_split(
    features_df: pd.DataFrame,
    ratings_df: pd.DataFrame,
    feature_cols: list[str],
    arch_cols: list[str],
    route_indices: list[int],
    split_name: str,
) -> pd.DataFrame:
    id_cols = [
        c for c in ["location_name", "terrain_type", "target_distance_m", "variant_idx"] if c in features_df.columns
    ]
    base = features_df.loc[route_indices, id_cols + feature_cols].copy()
    base["route_id"] = base.index
    base["split"] = split_name

    ratings_part = ratings_df.loc[route_indices, arch_cols].copy()
    ratings_part["route_id"] = ratings_part.index

    melted = ratings_part.melt(
        id_vars=["route_id"],
        value_vars=arch_cols,
        var_name="archetype",
        value_name="rating",
    )
    out = melted.merge(base, on="route_id", how="left")
    out["rating"] = out["rating"].astype(np.float32)
    return out


def prepare_train_val_test(
    features_df: pd.DataFrame,
    ratings_df: pd.DataFrame,
    feature_cols: list[str],
    arch_cols: list[str] | None = None,
    ratios: tuple[float, float, float] = (0.70, 0.20, 0.10),
    seed: int = 42,
) -> SplitDatasets:
    if len(features_df) != len(ratings_df):
        raise ValueError(f"Row count mismatch: features={len(features_df)}, ratings={len(ratings_df)}")
    if len(feature_cols) != 12:
        raise ValueError(f"Expected 12 features, got {len(feature_cols)}")

    cols_arch = arch_cols or [c for c in ARCHETYPE_COLS if c in ratings_df.columns]
    if not cols_arch:
        raise ValueError("No archetype columns found in ratings_df")

    f_reset = features_df.reset_index(drop=True)
    r_reset = ratings_df.reset_index(drop=True)

    route_splits = _stratified_route_split(f_reset, r_reset, ratios=ratios, seed=seed)

    s_tr, s_va, s_te = set(route_splits["train"]), set(route_splits["val"]), set(route_splits["test"])
    assert s_tr.isdisjoint(s_va) and s_tr.isdisjoint(s_te) and s_va.isdisjoint(s_te)

    train_df = _melt_split(f_reset, r_reset, feature_cols, cols_arch, route_splits["train"], "train")
    val_df = _melt_split(f_reset, r_reset, feature_cols, cols_arch, route_splits["val"], "val")
    test_df = _melt_split(f_reset, r_reset, feature_cols, cols_arch, route_splits["test"], "test")

    return SplitDatasets(train=train_df, val=val_df, test=test_df, route_splits=route_splits)


def save_splits(datasets: SplitDatasets, out_dir: Path) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    datasets.train.to_csv(out_dir / "train_melted.csv", index=False)
    datasets.val.to_csv(out_dir / "val_melted.csv", index=False)
    datasets.test.to_csv(out_dir / "test_melted.csv", index=False)
    (out_dir / "route_splits.json").write_text(
        json.dumps(datasets.route_splits, indent=2),
        encoding="utf-8",
    )
