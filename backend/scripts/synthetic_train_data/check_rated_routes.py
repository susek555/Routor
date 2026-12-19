import argparse
from pathlib import Path

import matplotlib.pyplot as plt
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


def plot_archetype_disagreement(
    ratings_csv: Path,
    output_path: Path,
    n_routes: int = 14,
) -> float:
    df = pd.read_csv(ratings_csv)
    arch_cols = [c for c in ARCHETYPE_COLS if c in df.columns]
    if not arch_cols:
        raise ValueError("No expected archetype columns found in CSV.")

    ratings = df[arch_cols].astype(float)

    if "location_name" in df.columns:
        variant_part = (
            df["variant_idx"].astype(str)
            if "variant_idx" in df.columns
            else pd.Series(df.index.astype(str), index=df.index)
        )
        route_labels = df["location_name"].astype(str) + " #" + variant_part
    else:
        route_labels = pd.Series([f"route_{i}" for i in range(len(df))], index=df.index)

    corr = ratings.corr()

    route_std = ratings.std(axis=1)
    top_idx = route_std.sort_values(ascending=False).head(n_routes).index
    sub_ratings = ratings.loc[top_idx].copy()
    sub_labels = route_labels.loc[top_idx].tolist()

    fig, (ax_corr, ax_heat) = plt.subplots(
        1,
        2,
        figsize=(16, 7.5),
        gridspec_kw={"width_ratios": [1.05, 1.35]},
    )

    im_corr = ax_corr.imshow(corr.to_numpy(), vmin=-1.0, vmax=1.0, cmap="coolwarm")
    ax_corr.set_xticks(range(len(arch_cols)))
    ax_corr.set_yticks(range(len(arch_cols)))
    ax_corr.set_xticklabels(arch_cols, rotation=40, ha="right", fontsize=9)
    ax_corr.set_yticklabels(arch_cols, fontsize=9)
    ax_corr.set_title("Rating Correlation Across Archetypes", fontsize=12, fontweight="bold", pad=10)

    for i in range(len(arch_cols)):
        for j in range(len(arch_cols)):
            val = corr.iloc[i, j]
            text_color = "white" if abs(val) > 0.55 else "black"
            ax_corr.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=8, color=text_color)

    cbar_corr = fig.colorbar(im_corr, ax=ax_corr, fraction=0.046, pad=0.04)
    cbar_corr.set_label("Pearson Correlation", fontsize=9)

    im_heat = ax_heat.imshow(sub_ratings.to_numpy(), vmin=1.0, vmax=5.0, cmap="YlGnBu", aspect="auto")
    ax_heat.set_xticks(range(len(arch_cols)))
    ax_heat.set_yticks(range(len(sub_labels)))
    ax_heat.set_xticklabels(arch_cols, rotation=40, ha="right", fontsize=9)
    ax_heat.set_yticklabels(
        [f"{lbl} (std={route_std.loc[idx]:.2f})" for lbl, idx in zip(sub_labels, top_idx)],
        fontsize=8.5,
    )
    ax_heat.set_title(
        f"Top {len(sub_labels)} Routes by Rating Disagreement",
        fontsize=12,
        fontweight="bold",
        pad=10,
    )

    for i in range(len(sub_ratings)):
        for j in range(len(arch_cols)):
            val = int(sub_ratings.iloc[i, j])
            text_color = "white" if val >= 4 else "black"
            ax_heat.text(j, i, f"{val}", ha="center", va="center", fontsize=8.5, fontweight="bold", color=text_color)

    cbar_heat = fig.colorbar(im_heat, ax=ax_heat, fraction=0.046, pad=0.04)
    cbar_heat.set_label("Rating (1-5)", fontsize=9)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.tight_layout()
    plt.savefig(output_path, dpi=180)
    plt.close(fig)

    main_8 = [c for c in arch_cols if c != "chaos_sloppy_loop"]
    return float(ratings[main_8].std(axis=1).mean())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Visualize rating agreement and disagreement across archetypes per route."
    )
    parser.add_argument(
        "ratings_csv",
        nargs="?",
        type=Path,
        default=Path("route_ratings_1_5_9archetypes.csv"),
        help="CSV file produced by the rating generator script",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("archetype_disagreement.png"),
        help="Output image path",
    )
    parser.add_argument(
        "--n-routes",
        type=int,
        default=14,
        help="Number of most controversial routes to show in the right panel",
    )
    args = parser.parse_args()

    mean_std_8 = plot_archetype_disagreement(
        ratings_csv=args.ratings_csv,
        output_path=args.output,
        n_routes=args.n_routes,
    )
    print(f"Saved chart to {args.output}")
    print(f"Mean per-route std across the 8 main archetypes: {mean_std_8:.2f}")


if __name__ == "__main__":
    main()
