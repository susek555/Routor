import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

ARCHETYPES = [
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


def plot_rating_distributions(
    ratings_csv: Path,
    output_png: Path,
    title: str = "Distribution of ratings (1-5) for 9 archetypes",
) -> None:
    df = pd.read_csv(ratings_csv)
    arch_cols = [c for c in ARCHETYPES if c in df.columns]
    if not arch_cols:
        raise ValueError(f"Brak kolumn archetypow w pliku {ratings_csv}")

    fig, axes = plt.subplots(3, 3, figsize=(13, 10), sharex=True, sharey=True)
    axes_flat = axes.flatten()

    for idx, col in enumerate(arch_cols):
        ax = axes_flat[idx]
        counts = df[col].value_counts().reindex([1, 2, 3, 4, 5], fill_value=0)
        mean_val = float(df[col].mean())

        ax.bar(
            [1, 2, 3, 4, 5],
            counts.values,
            color="#1f6feb",
            alpha=0.88,
            edgecolor="white",
        )
        ax.set_title(f"{col} (sr={mean_val:.2f})", fontsize=9.5, fontweight="bold")
        ax.set_xticks([1, 2, 3, 4, 5])
        ax.grid(axis="y", linestyle="--", alpha=0.35)

    for ax in axes_flat[len(arch_cols) :]:
        ax.set_visible(False)

    plt.suptitle(f"{title} (N={len(df)})", fontsize=13, fontweight="bold")
    plt.tight_layout()
    plt.savefig(output_png, dpi=150)
    plt.close(fig)
    print(f"Zapisano wykres do {output_png}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Rysuje siatke 3x3 rozkladu ocen 1-5 dla 9 archetypow.")
    parser.add_argument(
        "input_csv",
        nargs="?",
        type=Path,
        default=Path("route_ratings_1_5_9archetypes.csv"),
        help="Wejsciowy plik CSV z ocenami 1-5",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("archetype_ratings_dist.png"),
        help="Sciezka wyjsciowa dla pliku PNG",
    )
    parser.add_argument(
        "--title",
        type=str,
        default="Rozklad ocen (1-5) dla 9 archetypow",
        help="Tytul wykresu",
    )
    args = parser.parse_args()
    plot_rating_distributions(args.input_csv, args.output, args.title)


if __name__ == "__main__":
    main()
