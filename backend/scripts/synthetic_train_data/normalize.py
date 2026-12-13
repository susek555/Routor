import argparse
import json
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

LOG1P_FEATURES = {
    "dist_err_rel",
    "share_steps",
    "elevation_gain_per_km",
    "max_grade_abs",
    "overlap_ratio",
    "loop_area_per_km",
}


def fit_bounds(
    df: pd.DataFrame,
    feature_cols: list[str],
    q_low: float = 1.0,
    q_high: float = 99.0,
) -> dict[str, dict[str, float | bool]]:
    bounds: dict[str, dict[str, float | bool]] = {}
    for col in feature_cols:
        series = df[col].astype(float)
        use_log1p = col in LOG1P_FEATURES
        if use_log1p:
            series = np.log1p(series.clip(lower=0.0))
        lo, hi = np.percentile(series.dropna().to_numpy(dtype=float), [q_low, q_high])
        bounds[col] = {
            "p_low": float(lo),
            "p_high": float(hi),
            "log1p": use_log1p,
        }
    return bounds


def normalize_to_01(
    df: pd.DataFrame,
    feature_cols: list[str],
    bounds: dict[str, dict[str, float | bool]],
    clip: bool = True,
) -> pd.DataFrame:
    out = df.copy()
    for col in feature_cols:
        series = out[col].astype(float)
        spec = bounds[col]
        if bool(spec["log1p"]):
            series = np.log1p(series.clip(lower=0.0))
        lo = float(spec["p_low"])
        hi = float(spec["p_high"])
        if abs(hi - lo) < 1e-12:
            scaled = pd.Series(0.5, index=df.index, dtype=float)
        else:
            scaled = (series - lo) / (hi - lo)
        out[col] = scaled.clip(0.0, 1.0) if clip else scaled
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalizuje 12 cech trasy w CSV do przedziału [0.0, 1.0] z zadanym marginesem kwantylowym."
    )
    parser.add_argument("input_csv", type=Path, help="Wejściowy plik CSV z surowymi cechami")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("route_feature_vectors_2.csv"),
        help="Wyjściowy plik CSV ze znormalizowanymi cechami",
    )
    parser.add_argument(
        "--bounds-out",
        type=Path,
        default=Path("normalization_bounds_12f.json"),
        help="Ścieżka do zapisu parametrów normalizacji (JSON)",
    )
    parser.add_argument("--q-low", type=float, default=1.0, help="Dolny percentyl (np. 0.0 lub 1.0)")
    parser.add_argument("--q-high", type=float, default=99.0, help="Górny percentyl (np. 100.0 lub 99.0)")
    parser.add_argument("--no-clip", action="store_true", help="Nie przycinaj wartości do [0.0, 1.0]")
    args = parser.parse_args()

    df = pd.read_csv(args.input_csv)
    feature_cols = [c for c in df.columns if c not in META_COLS]
    if len(feature_cols) != 12:
        raise ValueError(f"Oczekiwano 12 cech, znaleziono {len(feature_cols)}: {feature_cols}")

    bounds = fit_bounds(df, feature_cols, q_low=args.q_low, q_high=args.q_high)
    df_norm = normalize_to_01(df, feature_cols, bounds, clip=not args.no_clip)

    df_norm.to_csv(args.output, index=False)
    args.bounds_out.write_text(json.dumps(bounds, indent=2), encoding="utf-8")

    print(f"Zapisano {len(df_norm)} wierszy do {args.output} (percentyle P{args.q_low}-P{args.q_high})")


if __name__ == "__main__":
    main()
