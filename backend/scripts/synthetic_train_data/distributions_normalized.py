import math
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def plot_global_distributions(
    df: pd.DataFrame,
    features: list[str],
    output_path: Path,
    bins: int = 25,
) -> None:
    n_feats = len(features)
    ncols = 4
    nrows = math.ceil(n_feats / ncols)

    fig, axes = plt.subplots(nrows, ncols, figsize=(16, 3.3 * nrows))
    axes_flat = np.atleast_1d(axes).flatten()

    for idx, col in enumerate(features):
        ax = axes_flat[idx]
        s = df[col].dropna()
        med = s.median()
        mean = s.mean()
        skew = s.skew()

        ax.hist(
            s,
            bins=bins,
            color="#2b6cb0",
            alpha=0.82,
            edgecolor="white",
            linewidth=0.5,
        )
        ax.axvline(med, color="#dd6b20", linestyle="--", linewidth=1.4, label=f"med={med:.3f}")
        ax.axvline(mean, color="#2f855a", linestyle=":", linewidth=1.4, label=f"mean={mean:.3f}")
        ax.set_title(f"{col} (skew={skew:.2f})", fontsize=9.5, fontweight="bold")
        ax.tick_params(axis="both", labelsize=8)
        ax.legend(loc="upper right", fontsize=7)
        ax.grid(axis="y", linestyle="--", alpha=0.35)

    for idx in range(n_feats, len(axes_flat)):
        axes_flat[idx].axis("off")

    plt.suptitle(
        f"Distributions of {n_feats} features in the entire dataset (N = {len(df)})",
        fontsize=14,
        fontweight="bold",
    )
    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close(fig)


def plot_by_location_boxplots(
    df: pd.DataFrame,
    features: list[str],
    output_path: Path,
    location_col: str = "location_name",
    sort_by_feature: str = "elevation_gain_per_km",
) -> None:
    order_col = sort_by_feature if sort_by_feature in features else features[0]
    loc_order = df.groupby(location_col)[order_col].median().sort_values(ascending=True).index.tolist()

    n_feats = len(features)
    ncols = 3
    nrows = math.ceil(n_feats / ncols)

    fig, axes = plt.subplots(
        nrows,
        ncols,
        figsize=(6.2 * ncols, max(5.5, 0.42 * len(loc_order) * nrows)),
        sharey=True,
    )
    axes_flat = np.atleast_1d(axes).flatten()

    for idx, col in enumerate(features):
        ax = axes_flat[idx]
        grouped_data = [df.loc[df[location_col] == loc, col].dropna().values for loc in loc_order]
        show_labels = idx % ncols == 0
        y_labels = loc_order if show_labels else ["" for _ in loc_order]

        ax.boxplot(
            grouped_data,
            vert=False,
            tick_labels=y_labels,
            patch_artist=True,
            boxprops={"facecolor": "white", "edgecolor": "#222222", "linewidth": 1.0},
            whiskerprops={"color": "#222222", "linewidth": 1.0},
            capprops={"color": "#222222", "linewidth": 1.0},
            medianprops={"color": "#dd6b20", "linewidth": 1.5},
            flierprops={
                "marker": "o",
                "markersize": 4.5,
                "markerfacecolor": "white",
                "markeredgecolor": "#222222",
            },
        )
        ax.set_title(col, fontsize=10, fontweight="bold")
        ax.set_xlabel(col, fontsize=9)
        ax.tick_params(axis="both", labelsize=8.5)
        ax.grid(axis="x", linestyle="--", alpha=0.45)

    for idx in range(n_feats, len(axes_flat)):
        axes_flat[idx].axis("off")

    plt.suptitle(
        f"Distributions of features by locations (sorted by median {order_col})",
        fontsize=13.5,
        fontweight="bold",
    )
    plt.tight_layout(rect=[0, 0, 1, 0.98])
    plt.savefig(output_path, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    csv_path = Path("route_feature_vectors_normalized.csv")
    df = pd.read_csv(csv_path)

    meta_cols = {
        "location_name",
        "terrain_type",
        "target_distance_m",
        "actual_distance_m",
        "variant_idx",
        "fitness",
    }
    feature_cols = [c for c in df.columns if c not in meta_cols]

    plot_global_distributions(
        df=df,
        features=feature_cols,
        output_path=Path("global_distributions_normalized.png"),
        bins=25,
    )
    plot_by_location_boxplots(
        df=df,
        features=feature_cols,
        output_path=Path("by_location_boxplots_normalized.png"),
        location_col="location_name",
        sort_by_feature="elevation_gain_per_km",
    )
