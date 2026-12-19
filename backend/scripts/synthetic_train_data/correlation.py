from pathlib import Path
import matplotlib.pyplot as plt
import pandas as pd


def plot_correlation_matrices(
    df: pd.DataFrame,
    features: list[str],
    output_path: Path,
) -> None:
    corr_pearson = df[features].corr(method="pearson")
    corr_spearman = df[features].corr(method="spearman")

    fig, axes = plt.subplots(1, 2, figsize=(22, 8.5), gridspec_kw={"wspace": 0.14})

    for ax, mat, title in [
        (axes[0], corr_pearson, f"Pearson Correlation Matrix ({len(features)} features, N={len(df)})"),
        (axes[1], corr_spearman, f"Spearman Correlation Matrix ({len(features)} features, N={len(df)})"),
    ]:
        im = ax.imshow(mat.values, cmap="coolwarm", vmin=-1.0, vmax=1.0, aspect="auto")
        ax.set_xticks(range(len(features)))
        ax.set_yticks(range(len(features)))
        ax.set_xticklabels(features, rotation=45, ha="right", fontsize=8.5)
        ax.set_yticklabels(features, fontsize=8.5)
        ax.set_title(title, fontsize=11.5, fontweight="bold", pad=10)

        for i in range(len(features)):
            for j in range(len(features)):
                val = mat.values[i, j]
                text_color = "white" if abs(val) > 0.55 else "#111111"
                ax.text(
                    j,
                    i,
                    f"{val:.2f}",
                    ha="center",
                    va="center",
                    fontsize=7.2,
                    color=text_color,
                    fontweight="bold" if (i != j and abs(val) >= 0.5) else "normal",
                )

    fig.subplots_adjust(left=0.09, right=0.91, top=0.92, bottom=0.18, wspace=0.14)
    cbar_ax = fig.add_axes([0.925, 0.22, 0.015, 0.65])
    cbar = fig.colorbar(im, cax=cbar_ax)
    cbar.set_label("Correlation Coefficient", fontsize=9.5)

    plt.savefig(output_path, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    csv_path = Path("route_feature_vectors.csv")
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

    plot_correlation_matrices(
        df=df,
        features=feature_cols,
        output_path=Path("correlation_matrix.png"),
    )
