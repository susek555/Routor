from __future__ import annotations

import copy
import json
import logging
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import torch
from src.generate_routes.preferences.NN.config import (
    FinetuneConfig,
    PreferencesNetworkConfig,
)
from src.generate_routes.preferences.NN.network import PreferencesNetwork
from src.generate_routes.preferences.NN.trainer import (
    FinetuneResult,
    RatingRecord,
    UserTrainer,
    UserTrainingState,
)

DEFAULT_SHOTS: tuple[int, ...] = (0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40)
DEFAULT_SEEDS: tuple[int, ...] = (42, 43, 44, 45, 46)
DEFAULT_DRIFT_SHOTS: tuple[int, ...] = (0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 24, 28, 32, 36, 40)
DEFAULT_DIST_SHOTS: tuple[int, ...] = (0, 20, 40, 60, 80)
DEFAULT_PRE_FLIP_STEP: int = 4

DEFAULT_FLIP_PAIRS: tuple[tuple[str, str], ...] = (
    ("chaos_sloppy_loop", "quiet_neighborhood"),
    ("straight_flow", "twisty_technical"),
    ("road_asphalt", "trail_nature"),
)

OPPOSITE_ARCHETYPES: dict[str, str] = {
    "chaos_sloppy_loop": "quiet_neighborhood",
    "quiet_neighborhood": "chaos_sloppy_loop",
    "straight_flow": "twisty_technical",
    "twisty_technical": "straight_flow",
    "road_asphalt": "trail_nature",
    "trail_nature": "road_asphalt",
    "urban_grid_explorer": "hill_climber",
    "hill_climber": "urban_grid_explorer",
    "flat_cruiser": "twisty_technical",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def setup_logger(out_dir: Path, name: str = "eval_finetune_curves") -> logging.Logger:
    out_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)

        fh = logging.FileHandler(out_dir / "finetune_curves.log", encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    return logger


def load_base_checkpoint(ckpt_path: Path) -> tuple[PreferencesNetwork, dict[str, torch.Tensor], list[str], str]:
    ckpt = torch.load(ckpt_path, map_location="cpu")
    net_cfg_raw = ckpt["net_config"]
    net_cfg = (
        net_cfg_raw if isinstance(net_cfg_raw, PreferencesNetworkConfig) else PreferencesNetworkConfig(**net_cfg_raw)
    )
    model = PreferencesNetwork(net_cfg)
    state_dict = {k: v.detach().cpu().clone() for k, v in ckpt["state_dict"].items()}
    model.load_state_dict(state_dict)
    model.eval()

    feature_cols = list(ckpt.get("feature_cols") or model.config.feature_cols)
    base_version = str(ckpt.get("base_version") or ckpt.get("best_epoch") or ckpt_path.stem)
    return model, state_dict, feature_cols, base_version


def _df_to_records(df: pd.DataFrame, feature_cols: list[str], start_seq: int = 1) -> list[RatingRecord]:
    feats = df[feature_cols].to_numpy(dtype=np.float32)
    ratings = df["rating"].to_numpy(dtype=np.float32)
    return [
        RatingRecord(seq_num=start_seq + idx, feature_vec=feats[idx], rating=float(ratings[idx]))
        for idx in range(len(df))
    ]


def _compute_rmse(model: PreferencesNetwork, df: pd.DataFrame, feature_cols: list[str]) -> float:
    if len(df) == 0:
        return float("nan")
    x = torch.from_numpy(df[feature_cols].to_numpy(dtype=np.float32))
    y = df["rating"].to_numpy(dtype=np.float32)
    model.eval()
    with torch.no_grad():
        pred = model(x).cpu().numpy()
    return float(np.sqrt(np.mean((pred - y) ** 2)))


def _compute_weight_delta_l2(
    model: PreferencesNetwork,
    anchor_state_dict: dict[str, torch.Tensor],
) -> float:
    sq_sum = 0.0
    for name, param in model.named_parameters():
        anchor = anchor_state_dict.get(name)
        if anchor is None:
            continue
        diff = param.detach().cpu() - anchor.detach().cpu().to(dtype=param.dtype)
        sq_sum += float(diff.pow(2).sum().item())
    return float(np.sqrt(sq_sum))


def _build_trainer_for_seed(
    base_state: dict[str, torch.Tensor],
    net_cfg: PreferencesNetworkConfig,
    base_ft_cfg: FinetuneConfig | None,
    seed: int,
) -> UserTrainer:
    ft_cfg = replace(base_ft_cfg if base_ft_cfg is not None else FinetuneConfig(), device="cpu", seed=seed)
    model = PreferencesNetwork(net_cfg)
    model.load_state_dict(copy.deepcopy(base_state))
    anchor = {k: v.detach().cpu().clone() for k, v in base_state.items()}
    return UserTrainer(
        model=model,
        anchor_state_dict=anchor,
        config=ft_cfg,
    )


def _prepare_archetype_split(
    df: pd.DataFrame,
    archetype: str,
    rng: np.random.Generator | None = None,
    shuffle: bool = False,
) -> pd.DataFrame:
    sub = df[df["archetype"] == archetype].copy()
    if "route_id" in sub.columns:
        sub = sub.drop_duplicates(subset=["route_id"])
    if shuffle and rng is not None and len(sub) > 0:
        sub = sub.iloc[rng.permutation(len(sub))]
    return sub.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Fine-tuning curves
# ---------------------------------------------------------------------------


def run_seed_curves(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig | None,
    out_dir: Path,
    seed: int,
    shots: tuple[int, ...] = DEFAULT_SHOTS,
    logger: logging.Logger | None = None,
    defer_min_samples: int | None = None,
    dist_archetype: str | None = None,
    dist_shots: tuple[int, ...] = DEFAULT_DIST_SHOTS,
    dist_rows_sink: list[dict[str, Any]] | None = None,
) -> pd.DataFrame:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = logger or setup_logger(out_dir)

    base_model, base_state, feature_cols, base_version = load_base_checkpoint(ckpt_path)
    net_cfg = base_model.config
    effective_cfg = replace(finetune_cfg if finetune_cfg is not None else FinetuneConfig(), device="cpu", seed=seed)

    ordered_shots = sorted(set(int(s) for s in shots))
    dist_shots_set = {int(s) for s in dist_shots}
    max_shot = max(ordered_shots)
    archetypes = sorted(train_df["archetype"].unique())

    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []

    for arch in archetypes:
        arch_train = _prepare_archetype_split(train_df, arch, rng=rng, shuffle=True)
        arch_test = _prepare_archetype_split(test_df, arch, shuffle=False)

        if len(arch_train) < max_shot:
            log.warning(
                "seed=%d | arch=%s | only %d train routes (requested %d)", seed, arch, len(arch_train), max_shot
            )

        all_records = _df_to_records(arch_train, feature_cols)
        trainer = _build_trainer_for_seed(base_state, net_cfg, effective_cfg, seed=seed)
        state = UserTrainingState(
            user_id=f"arch_{arch}_seed_{seed}",
            base_version=base_version,
            last_processed_seq=0,
            total_ratings_count=0,
        )

        collect_dist_here = dist_rows_sink is not None and dist_archetype == arch
        x_test_dist = (
            torch.from_numpy(arch_test[feature_cols].to_numpy(dtype=np.float32)) if collect_dist_here else None
        )
        y_true_dist = arch_test["rating"].to_numpy(dtype=np.float32) if collect_dist_here else None

        prev_k = 0
        last_result: FinetuneResult | None = None

        for target_k in ordered_shots:
            k_eff = min(target_k, len(all_records))
            can_train = defer_min_samples is None or k_eff >= defer_min_samples
            if k_eff > prev_k and can_train:
                history_slice = all_records[:k_eff]
                state_in = UserTrainingState(
                    user_id=state.user_id,
                    base_version=state.base_version,
                    last_processed_seq=state.last_processed_seq,
                    total_ratings_count=k_eff,
                )
                last_result = trainer.tune(history=history_slice, user_state=state_in)
                state = UserTrainingState(
                    user_id=state.user_id,
                    base_version=state.base_version,
                    last_processed_seq=last_result.last_processed_seq,
                    total_ratings_count=last_result.total_ratings_count,
                )
                prev_k = k_eff

            if collect_dist_here and target_k in dist_shots_set and x_test_dist is not None and y_true_dist is not None:
                trainer.model.eval()
                with torch.no_grad():
                    y_pred_dist = trainer.model(x_test_dist).cpu().numpy()
                for yt, yp in zip(y_true_dist, y_pred_dist):
                    dist_rows_sink.append(
                        {
                            "seed": seed,
                            "archetype": arch,
                            "shots": target_k,
                            "y_true": float(yt),
                            "y_pred": float(yp),
                            "residual": float(yp - yt),
                        }
                    )

            test_rmse = _compute_rmse(trainer.model, arch_test, feature_cols)
            train_rmse = (
                _compute_rmse(trainer.model, arch_train.iloc[:k_eff], feature_cols) if k_eff > 0 else float("nan")
            )
            weight_delta_l2 = _compute_weight_delta_l2(trainer.model, trainer.anchor_state_dict)
            last_loss = (
                float(last_result.history[-1]["loss"])
                if last_result is not None and last_result.history
                else float("nan")
            )

            rows.append(
                {
                    "seed": seed,
                    "archetype": arch,
                    "shots_requested": target_k,
                    "shots_used": k_eff,
                    "test_rmse": test_rmse,
                    "train_rmse": train_rmse,
                    "weight_delta_l2": weight_delta_l2,
                    "last_loss": last_loss,
                    "trained": bool(last_result.trained) if (last_result and can_train) else False,
                    "regime": str(last_result.regime) if (last_result and can_train) else "deferred_cold_start",
                    "samples_used": int(last_result.samples_used) if last_result else 0,
                    "steps_used": int(last_result.steps_used) if last_result else 0,
                }
            )

        log.info(
            "seed=%d | arch=%s | test@0=%.4f -> test@%d=%.4f | train@%d=%.4f | ||dw||_2=%.4f | last_loss=%.4f",
            seed,
            arch,
            rows[-len(ordered_shots)]["test_rmse"],
            rows[-1]["shots_used"],
            rows[-1]["test_rmse"],
            rows[-1]["shots_used"],
            rows[-1]["train_rmse"],
            rows[-1]["weight_delta_l2"],
            rows[-1]["last_loss"],
        )

    df_seed = pd.DataFrame(rows)
    df_seed.to_csv(out_dir / f"curves_seed_{seed}.csv", index=False)

    seed_payload = {
        "seed": seed,
        "checkpoint_path": str(ckpt_path),
        "shots": list(ordered_shots),
        "defer_min_samples": defer_min_samples,
        "finetune_config": asdict(effective_cfg),
        "rows": rows,
    }
    (out_dir / f"curves_seed_{seed}.json").write_text(json.dumps(seed_payload, indent=2), encoding="utf-8")
    return df_seed


def aggregate_seed_curves(per_seed_dfs: list[pd.DataFrame], out_dir: Path) -> pd.DataFrame:
    out_dir = Path(out_dir)
    combined = pd.concat(per_seed_dfs, ignore_index=True)
    combined.to_csv(out_dir / "curves_all_seeds.csv", index=False)

    agg = (
        combined.groupby(["archetype", "shots_requested"], as_index=False)
        .agg(
            shots_used_mean=("shots_used", "mean"),
            rmse_mean=("test_rmse", "mean"),
            rmse_std=("test_rmse", "std"),
            rmse_median=("test_rmse", "median"),
            rmse_q25=("test_rmse", lambda s: float(np.percentile(s, 25))),
            rmse_q75=("test_rmse", lambda s: float(np.percentile(s, 75))),
            train_rmse_mean=("train_rmse", "mean"),
            train_rmse_std=("train_rmse", "std"),
            weight_delta_l2_mean=("weight_delta_l2", "mean"),
            last_loss_mean=("last_loss", "mean"),
            n_seeds=("seed", "nunique"),
        )
        .sort_values(["archetype", "shots_requested"])
        .reset_index(drop=True)
    )
    agg["rmse_std"] = agg["rmse_std"].fillna(0.0)
    agg["train_rmse_std"] = agg["train_rmse_std"].fillna(0.0)
    agg.to_csv(out_dir / "curves_aggregated.csv", index=False)
    return agg


def plot_aggregated_curves(agg_df: pd.DataFrame, out_path: Path | None = None, ncols: int = 3) -> plt.Figure:
    archetypes = sorted(agg_df["archetype"].unique())
    nrows = int(np.ceil(len(archetypes) / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(4.8 * ncols, 3.4 * nrows), sharex=True)
    axes_flat = np.array(axes).reshape(-1)

    for ax, arch in zip(axes_flat, archetypes):
        sub = agg_df[agg_df["archetype"] == arch].sort_values("shots_requested")
        x = sub["shots_requested"].to_numpy()
        mean = sub["rmse_mean"].to_numpy()
        std = sub["rmse_std"].to_numpy()
        train_mean = sub["train_rmse_mean"].to_numpy()
        base_val = float(mean[0])

        ax.plot(x, mean, marker="o", linewidth=2, label="test RMSE (mean)")
        ax.fill_between(x, mean - std, mean + std, alpha=0.22, label="test ±1 std")
        ax.plot(x, train_mean, marker="x", linestyle="--", linewidth=1.4, label="train RMSE (seen)")
        ax.axhline(base_val, linestyle=":", color="gray", linewidth=1.2, label="0-shot base")
        ax.set_title(arch)
        ax.set_ylabel("RMSE")
        ax.grid(True, alpha=0.3)

    for ax in axes_flat[len(archetypes) :]:
        ax.axis("off")

    axes_flat[0].legend(loc="upper right", fontsize=8)
    fig.supxlabel("Routes used for fine-tuning (shots)", fontsize=10.5)
    fig.tight_layout(rect=(0.0, 0.02, 1.0, 1.0))
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


def compare_immediate_vs_deferred(
    agg_immediate: pd.DataFrame,
    agg_deferred: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compare immediate fine-tuning (start@1) against deferred cold-start (start@K)."""
    merged = agg_immediate.merge(
        agg_deferred,
        on=["archetype", "shots_requested"],
        suffixes=("_immediate", "_deferred"),
    ).sort_values(["archetype", "shots_requested"])

    merged["delta_mean"] = merged["rmse_mean_immediate"] - merged["rmse_mean_deferred"]
    merged["delta_std"] = merged["rmse_std_immediate"] - merged["rmse_std_deferred"]
    merged["immediate_wins_mean"] = merged["delta_mean"] < 0.0

    summary = (
        merged.groupby("shots_requested", as_index=False)
        .agg(
            mean_immediate=("rmse_mean_immediate", "mean"),
            std_immediate=("rmse_std_immediate", "mean"),
            mean_deferred=("rmse_mean_deferred", "mean"),
            std_deferred=("rmse_std_deferred", "mean"),
            delta_mean=("delta_mean", "mean"),
            delta_std=("delta_std", "mean"),
            wins_mean=("immediate_wins_mean", "sum"),
            n_archetypes=("archetype", "nunique"),
        )
        .sort_values("shots_requested")
        .reset_index(drop=True)
    )
    return summary, merged


def plot_policy_comparison_grid(
    agg_immediate: pd.DataFrame,
    agg_deferred: pd.DataFrame,
    *,
    defer_min_samples: int = 5,
    ncols: int = 3,
    out_path: Path | None = None,
) -> plt.Figure:
    """Grid (default 3x3) comparing immediate (1-stage) vs deferred (start@K)."""
    _, merged = compare_immediate_vs_deferred(agg_immediate, agg_deferred)
    archetypes = sorted(merged["archetype"].unique())
    nrows = int(np.ceil(len(archetypes) / ncols))

    fig, axes = plt.subplots(nrows, ncols, figsize=(5.0 * ncols, 3.6 * nrows), sharex=True)
    axes_flat = list(np.array(axes).reshape(-1))

    for idx, (ax, arch) in enumerate(zip(axes_flat, archetypes)):
        sub = merged[merged["archetype"] == arch].sort_values("shots_requested")
        x = sub["shots_requested"].to_numpy()
        mi = sub["rmse_mean_immediate"].to_numpy()
        si = sub["rmse_std_immediate"].to_numpy()
        md = sub["rmse_mean_deferred"].to_numpy()

        ax.plot(x, mi, marker="o", markersize=3.5, linewidth=2.0, color="#1f77b4", label="immediate (start@1)")
        ax.fill_between(x, mi - si, mi + si, alpha=0.16, color="#1f77b4", label="immediate ±1 std")
        ax.plot(
            x,
            md,
            marker="^",
            markersize=3.2,
            linestyle="--",
            linewidth=1.7,
            color="#ff7f0e",
            label=f"deferred (start@{defer_min_samples})",
        )
        ax.axvline(
            defer_min_samples,
            linestyle=":",
            color="#9467bd",
            linewidth=1.1,
            alpha=0.85,
            label=f"defer@{defer_min_samples}",
        )

        ax.set_title(arch, fontsize=10)
        if idx % ncols == 0:
            ax.set_ylabel("RMSE")
        ax.grid(True, alpha=0.28)

    for ax in axes_flat[len(archetypes) :]:
        ax.axis("off")

    if axes_flat:
        axes_flat[0].legend(loc="upper right", fontsize=7.5)

    fig.supxlabel("Routes used for fine-tuning (shots)", fontsize=10.5)
    fig.tight_layout(rect=(0.0, 0.02, 1.0, 1.0))
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


def plot_policy_comparison(
    agg_immediate: pd.DataFrame,
    agg_deferred: pd.DataFrame,
    *,
    defer_min_samples: int = 5,
    out_path: Path | None = None,
) -> plt.Figure:
    """Standalone aggregated RMSE panel (immediate vs deferred) with Δ RMSE summary below."""
    summary, _ = compare_immediate_vs_deferred(agg_immediate, agg_deferred)

    fig = plt.figure(figsize=(12.0, 6.6))
    gs = fig.add_gridspec(2, 1, height_ratios=[2.4, 1.15], hspace=0.34)

    ax_agg = fig.add_subplot(gs[0, 0])
    xa = summary["shots_requested"].to_numpy()
    mia = summary["mean_immediate"].to_numpy()
    sia = summary["std_immediate"].to_numpy()
    mda = summary["mean_deferred"].to_numpy()

    ax_agg.plot(xa, mia, marker="o", markersize=4.0, linewidth=2.2, color="#1f77b4", label="immediate (mean)")
    ax_agg.fill_between(xa, mia - sia, mia + sia, alpha=0.14, color="#1f77b4", label="immediate ±1 mean std")
    ax_agg.plot(
        xa,
        mda,
        marker="^",
        markersize=3.8,
        linestyle="--",
        linewidth=1.8,
        color="#ff7f0e",
        label=f"deferred start@{defer_min_samples} (mean)",
    )
    ax_agg.axvline(defer_min_samples, linestyle=":", color="#9467bd", linewidth=1.1, alpha=0.9)

    n_arch = int(summary["n_archetypes"].iloc[0]) if len(summary) else 0
    ax_agg.set_title(f"Aggregated RMSE across all {n_arch} archetypes", fontsize=11)
    ax_agg.set_ylabel("Mean RMSE")
    ax_agg.grid(True, alpha=0.28)
    ax_agg.legend(loc="upper right", fontsize=8.5)

    ax_delta = fig.add_subplot(gs[1, 0], sharex=ax_agg)
    yk = summary["delta_mean"].to_numpy()
    colors = ["#2ca02c" if v < 0 else "#d62728" for v in yk]

    ax_delta.bar(xa, yk, width=1.2, color=colors, alpha=0.8, label=f"immediate − deferred@{defer_min_samples}")
    ax_delta.axhline(0.0, color="black", linewidth=1.0)
    ax_delta.axvline(defer_min_samples, linestyle=":", color="#9467bd", linewidth=1.1, alpha=0.9)

    ax_delta.set_title("Aggregated Δ RMSE summary (<0 = immediate wins)", fontsize=10)
    ax_delta.set_xlabel("Routes used for fine-tuning (shots)")
    ax_delta.set_ylabel("Δ RMSE")
    ax_delta.grid(True, alpha=0.3)
    ax_delta.legend(loc="best", fontsize=8.5)

    fig.subplots_adjust(left=0.07, right=0.98, top=0.93, bottom=0.09)
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


# ---------------------------------------------------------------------------
# Rating distribution shifts (stacked vertically, 0..80 shots)
# ---------------------------------------------------------------------------


def collect_rating_distributions(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    *,
    finetune_cfg: FinetuneConfig | None = None,
    archetype: str = "road_asphalt",
    shots: tuple[int, ...] = DEFAULT_DIST_SHOTS,
    seed: int = 42,
    out_csv: Path | None = None,
) -> pd.DataFrame:
    """Collect y_true and y_pred distributions at selected K checkpoints for one archetype."""
    base_model, base_state, feature_cols, base_version = load_base_checkpoint(ckpt_path)
    net_cfg = base_model.config
    ordered_shots = sorted(set(int(s) for s in shots))
    max_shot = max(ordered_shots)

    rng = np.random.default_rng(seed)
    arch_train = _prepare_archetype_split(train_df, archetype, rng=rng, shuffle=True)
    arch_test = _prepare_archetype_split(test_df, archetype, shuffle=False)

    all_records = _df_to_records(arch_train[:max_shot], feature_cols)
    trainer = _build_trainer_for_seed(base_state, net_cfg, finetune_cfg, seed=seed)
    state = UserTrainingState(
        user_id=f"dist_{archetype}_seed_{seed}",
        base_version=base_version,
        last_processed_seq=0,
        total_ratings_count=0,
    )

    x_test = torch.from_numpy(arch_test[feature_cols].to_numpy(dtype=np.float32))
    y_true = arch_test["rating"].to_numpy(dtype=np.float32)

    prev_k = 0
    rows: list[dict[str, Any]] = []
    for target_k in ordered_shots:
        k_eff = min(target_k, len(all_records))
        if k_eff > prev_k:
            state_in = UserTrainingState(
                user_id=state.user_id,
                base_version=state.base_version,
                last_processed_seq=state.last_processed_seq,
                total_ratings_count=k_eff,
            )
            res = trainer.tune(history=all_records[:k_eff], user_state=state_in)
            state = UserTrainingState(
                user_id=state.user_id,
                base_version=state.base_version,
                last_processed_seq=res.last_processed_seq,
                total_ratings_count=res.total_ratings_count,
            )
            prev_k = k_eff

        trainer.model.eval()
        with torch.no_grad():
            y_pred = trainer.model(x_test).cpu().numpy()

        for yt, yp in zip(y_true, y_pred):
            rows.append(
                {
                    "seed": seed,
                    "archetype": archetype,
                    "shots": target_k,
                    "y_true": float(yt),
                    "y_pred": float(yp),
                    "residual": float(yp - yt),
                }
            )

    df_dist = pd.DataFrame(rows)
    if out_csv is not None:
        out_csv = Path(out_csv)
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        df_dist.to_csv(out_csv, index=False)
    return df_dist


def plot_rating_distribution_shifts(
    df_dist: pd.DataFrame,
    *,
    shots: tuple[int, ...] = DEFAULT_DIST_SHOTS,
    out_path: Path | None = None,
) -> plt.Figure:
    """Stacked boxplots: y_pred vs y_true spread on top, residual shift below."""
    archetype = str(df_dist["archetype"].iloc[0])
    available_shots = set(df_dist["shots"].astype(int).unique())
    ordered_shots = [int(s) for s in shots if int(s) in available_shots]

    fig, (ax_box, ax_res) = plt.subplots(2, 1, figsize=(10.5, 7.6))

    positions_true = np.arange(len(ordered_shots)) * 2.4
    positions_pred = positions_true + 0.85
    data_true = [df_dist[df_dist["shots"] == k]["y_true"].to_numpy() for k in ordered_shots]
    data_pred = [df_dist[df_dist["shots"] == k]["y_pred"].to_numpy() for k in ordered_shots]

    bp_t = ax_box.boxplot(data_true, positions=positions_true, widths=0.7, patch_artist=True)
    bp_p = ax_box.boxplot(data_pred, positions=positions_pred, widths=0.7, patch_artist=True)
    for box in bp_t["boxes"]:
        box.set(facecolor="#bdbdbd", alpha=0.7)
    for box in bp_p["boxes"]:
        box.set(facecolor="#1f77b4", alpha=0.55)

    ax_box.set_xticks(positions_true + 0.425)
    ax_box.set_xticklabels([f"K={k}" for k in ordered_shots])
    ax_box.set_ylabel("Rating")
    ax_box.set_title(f"{archetype}: y_true vs y_pred spread", fontsize=10.5)
    if bp_t["boxes"] and bp_p["boxes"]:
        ax_box.legend([bp_t["boxes"][0], bp_p["boxes"][0]], ["y_true", "y_pred"], loc="best", fontsize=8.5)
    ax_box.grid(True, axis="y", alpha=0.28)

    data_res = [df_dist[df_dist["shots"] == k]["residual"].to_numpy() for k in ordered_shots]
    positions_res = np.arange(1, len(ordered_shots) + 1)
    ax_res.boxplot(data_res, positions=positions_res, widths=0.5)
    ax_res.set_xticks(positions_res)
    ax_res.set_xticklabels([f"K={k}" for k in ordered_shots])
    ax_res.axhline(0.0, linestyle="--", color="black", linewidth=1.0)
    ax_res.set_ylabel("y_pred − y_true")
    ax_res.set_xlabel("Routes used for fine-tuning (shots)")
    ax_res.set_title("Residual shift across checkpoints", fontsize=10.5)
    ax_res.grid(True, axis="y", alpha=0.28)

    fig.tight_layout()
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


# ---------------------------------------------------------------------------
# 180-deg preference flip
# ---------------------------------------------------------------------------


def run_preference_flip_seed(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig | None = None,
    *,
    archetype: str,
    opposite_archetype: str,
    seed: int,
    initial_shots: int = 40,
    drift_shots: tuple[int, ...] = DEFAULT_DRIFT_SHOTS,
    pre_flip_step: int = DEFAULT_PRE_FLIP_STEP,
    logger: logging.Logger | None = None,
) -> pd.DataFrame:
    """Simulate 180-deg preference shift and record the FULL trajectory (initial phase + post-flip drift)."""
    base_model, base_state, feature_cols, base_version = load_base_checkpoint(ckpt_path)
    net_cfg = base_model.config
    rng = np.random.default_rng(seed)

    src_train = _prepare_archetype_split(train_df, archetype, rng=rng, shuffle=True)
    dst_train = _prepare_archetype_split(train_df, opposite_archetype, rng=rng, shuffle=True)
    src_test = _prepare_archetype_split(test_df, archetype, shuffle=False)
    dst_test = _prepare_archetype_split(test_df, opposite_archetype, shuffle=False)

    ordered_drift = sorted(set(int(s) for s in drift_shots))
    max_drift = max(ordered_drift)

    trainer = _build_trainer_for_seed(base_state, net_cfg, finetune_cfg, seed=seed)
    history: list[RatingRecord] = []
    rows: list[dict[str, Any]] = []

    k_init = min(int(initial_shots), len(src_train))
    state = UserTrainingState(
        user_id=f"flip_{archetype}_to_{opposite_archetype}_seed_{seed}",
        base_version=base_version,
        last_processed_seq=0,
        total_ratings_count=0,
    )

    step = max(1, int(pre_flip_step))
    pre_shots = sorted(set(list(range(0, k_init, step)) + [k_init]))
    src_records = _df_to_records(src_train.iloc[:k_init], feature_cols, start_seq=1)
    prev_k_init = 0
    last_res_init: FinetuneResult | None = None

    for target_k in pre_shots:
        if target_k > prev_k_init:
            history.extend(src_records[prev_k_init:target_k])
            last_res_init = trainer.tune(
                history=history,
                user_state=UserTrainingState(
                    user_id=state.user_id,
                    base_version=state.base_version,
                    last_processed_seq=state.last_processed_seq,
                    total_ratings_count=len(history),
                ),
            )
            state = UserTrainingState(
                user_id=state.user_id,
                base_version=state.base_version,
                last_processed_seq=last_res_init.last_processed_seq,
                total_ratings_count=last_res_init.total_ratings_count,
            )
            prev_k_init = target_k

        rmse_old = _compute_rmse(trainer.model, src_test, feature_cols)
        rmse_new = _compute_rmse(trainer.model, dst_test, feature_cols)
        rows.append(
            {
                "seed": seed,
                "archetype": archetype,
                "opposite_archetype": opposite_archetype,
                "phase": "initial",
                "initial_shots": k_init,
                "drift_shots": 0,
                "total_ratings": target_k,
                "rmse_old_archetype": rmse_old,
                "rmse_new_archetype": rmse_new,
                "weight_delta_l2": _compute_weight_delta_l2(trainer.model, trainer.anchor_state_dict),
                "regime": str(last_res_init.regime) if last_res_init else "cold_start",
            }
        )

    dst_records = _df_to_records(dst_train.iloc[:max_drift], feature_cols, start_seq=len(history) + 1)
    prev_k = 0
    last_res: FinetuneResult | None = last_res_init

    for target_k in ordered_drift:
        if target_k == 0:
            continue
        k_eff = min(target_k, len(dst_records))
        if k_eff > prev_k:
            history.extend(dst_records[prev_k:k_eff])
            last_res = trainer.tune(
                history=history,
                user_state=UserTrainingState(
                    user_id=state.user_id,
                    base_version=state.base_version,
                    last_processed_seq=state.last_processed_seq,
                    total_ratings_count=len(history),
                ),
            )
            state = UserTrainingState(
                user_id=state.user_id,
                base_version=state.base_version,
                last_processed_seq=last_res.last_processed_seq,
                total_ratings_count=last_res.total_ratings_count,
            )
            prev_k = k_eff

        rmse_old = _compute_rmse(trainer.model, src_test, feature_cols)
        rmse_new = _compute_rmse(trainer.model, dst_test, feature_cols)
        rows.append(
            {
                "seed": seed,
                "archetype": archetype,
                "opposite_archetype": opposite_archetype,
                "phase": "drift",
                "initial_shots": k_init,
                "drift_shots": target_k,
                "total_ratings": k_init + k_eff,
                "rmse_old_archetype": rmse_old,
                "rmse_new_archetype": rmse_new,
                "weight_delta_l2": _compute_weight_delta_l2(trainer.model, trainer.anchor_state_dict),
                "regime": str(last_res.regime) if last_res else "cold_start",
            }
        )

    if logger is not None:
        flip_row = next((r for r in rows if r["total_ratings"] == k_init), rows[0])
        logger.info(
            "flip | seed=%d | %s -> %s | old: %.4f -> %.4f (flip) -> %.4f | new: %.4f -> %.4f (flip) -> %.4f",
            seed,
            archetype,
            opposite_archetype,
            rows[0]["rmse_old_archetype"],
            flip_row["rmse_old_archetype"],
            rows[-1]["rmse_old_archetype"],
            rows[0]["rmse_new_archetype"],
            flip_row["rmse_new_archetype"],
            rows[-1]["rmse_new_archetype"],
        )

    return pd.DataFrame(rows)


def plot_preference_flip(
    agg_flip_df: pd.DataFrame,
    out_path: Path | None = None,
    *,
    pairs: tuple[tuple[str, str], ...] | None = DEFAULT_FLIP_PAIRS,
    max_pairs: int = 3,
    flip_point: int | None = None,
) -> plt.Figure:
    """Compact 180-deg drift panel: blue = active archetype (switches at K_flip), red = previous archetype."""
    available = [
        (str(a), str(b))
        for a, b in agg_flip_df[["archetype", "opposite_archetype"]]
        .drop_duplicates()
        .sort_values("archetype")
        .to_records(index=False)
    ]
    selected = [p for p in (pairs or available) if p in available][:max_pairs]
    ncols = max(1, len(selected))

    fig, axes = plt.subplots(1, ncols, figsize=(5.2 * ncols, 3.8), sharex=True)
    axes_list = list(np.array(axes).reshape(-1))

    for ax, (arch, opp) in zip(axes_list, selected):
        sub = agg_flip_df[agg_flip_df["archetype"] == arch].sort_values("total_ratings")
        k_flip = flip_point
        if k_flip is None and "initial_shots" in sub.columns:
            k_flip = int(sub["initial_shots"].iloc[0])

        pre = sub[sub["total_ratings"] <= k_flip]
        post = sub[sub["total_ratings"] >= k_flip]

        xp = pre["total_ratings"].to_numpy()
        pre_m = pre["rmse_old_mean"].to_numpy()
        pre_s = pre["rmse_old_std"].to_numpy()
        ax.plot(xp, pre_m, marker="o", markersize=3.5, linewidth=2.0, color="#1f77b4", label=f"active: {arch} → {opp}")
        ax.fill_between(xp, pre_m - pre_s, pre_m + pre_s, alpha=0.18, color="#1f77b4")

        xd = post["total_ratings"].to_numpy()
        new_m = post["rmse_new_mean"].to_numpy()
        new_s = post["rmse_new_std"].to_numpy()
        old_m = post["rmse_old_mean"].to_numpy()
        old_s = post["rmse_old_std"].to_numpy()

        ax.plot(xd, new_m, marker="o", markersize=3.5, linewidth=2.0, color="#1f77b4")
        ax.fill_between(xd, new_m - new_s, new_m + new_s, alpha=0.18, color="#1f77b4")

        ax.plot(
            xd,
            old_m,
            marker="x",
            markersize=4.0,
            linestyle="--",
            linewidth=1.7,
            color="#d62728",
            label=f"previous: {arch}",
        )
        ax.fill_between(xd, old_m - old_s, old_m + old_s, alpha=0.12, color="#d62728")

        if k_flip is not None:
            ax.axvline(k_flip, linestyle="-.", color="black", linewidth=1.2, label=f"180° flip (K={k_flip})")
            ax.axvspan(float(sub["total_ratings"].min()), k_flip, color="#f0f0f0", alpha=0.35, zorder=0)

        ax.set_title(f"{arch} → {opp}", fontsize=9.5)
        ax.set_xlabel("Total routes rated (full history)")
        ax.grid(True, alpha=0.28)
        ax.legend(loc="best", fontsize=7.5)

    axes_list[0].set_ylabel("RMSE")
    fig.tight_layout()
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


def run_preference_flip_experiment(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig | None = None,
    *,
    out_dir: Path = Path("finetune_preference_flip"),
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
    initial_shots: int = 40,
    drift_shots: tuple[int, ...] = DEFAULT_DRIFT_SHOTS,
    pre_flip_step: int = DEFAULT_PRE_FLIP_STEP,
    opposite_map: dict[str, str] | None = None,
    pairs: tuple[tuple[str, str], ...] | None = DEFAULT_FLIP_PAIRS,
    max_pairs: int = 3,
) -> dict[str, Any]:
    """Run multi-seed 180-deg preference flip experiment with FULL history for selected archetype pairs."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    logger = setup_logger(out_dir, name="eval_preference_flip")

    archetypes = set(train_df["archetype"].unique())
    if pairs is not None:
        selected_pairs = [(a, b) for a, b in pairs if a in archetypes and b in archetypes and a != b][:max_pairs]
    else:
        mapping = opposite_map or OPPOSITE_ARCHETYPES
        selected_pairs = [
            (arch, mapping[arch])
            for arch in sorted(archetypes)
            if arch in mapping and mapping[arch] in archetypes and mapping[arch] != arch
        ][:max_pairs]

    seed_frames: list[pd.DataFrame] = []
    for seed in seeds:
        for arch, opp in selected_pairs:
            df_one = run_preference_flip_seed(
                train_df=train_df,
                test_df=test_df,
                ckpt_path=ckpt_path,
                finetune_cfg=finetune_cfg,
                archetype=arch,
                opposite_archetype=opp,
                seed=seed,
                initial_shots=initial_shots,
                drift_shots=drift_shots,
                pre_flip_step=pre_flip_step,
                logger=logger,
            )
            seed_frames.append(df_one)

    combined = pd.concat(seed_frames, ignore_index=True)
    combined.to_csv(out_dir / "flip_all_seeds.csv", index=False)

    agg = (
        combined.groupby(["archetype", "opposite_archetype", "total_ratings"], as_index=False)
        .agg(
            initial_shots=("initial_shots", "first"),
            drift_shots=("drift_shots", "first"),
            phase=("phase", "first"),
            rmse_new_mean=("rmse_new_archetype", "mean"),
            rmse_new_std=("rmse_new_archetype", "std"),
            rmse_old_mean=("rmse_old_archetype", "mean"),
            rmse_old_std=("rmse_old_archetype", "std"),
            weight_delta_l2_mean=("weight_delta_l2", "mean"),
            n_seeds=("seed", "nunique"),
        )
        .sort_values(["archetype", "total_ratings"])
        .reset_index(drop=True)
    )
    agg["rmse_new_std"] = agg["rmse_new_std"].fillna(0.0)
    agg["rmse_old_std"] = agg["rmse_old_std"].fillna(0.0)
    agg.to_csv(out_dir / "flip_aggregated.csv", index=False)

    fig = plot_preference_flip(
        agg,
        out_path=out_dir / "preference_flip_curves.png",
        pairs=tuple(selected_pairs),
        max_pairs=max_pairs,
        flip_point=initial_shots,
    )
    logger.info("Saved preference flip results to %s", out_dir / "flip_aggregated.csv")

    return {"all_seeds": combined, "aggregated": agg, "figure": fig}


# ---------------------------------------------------------------------------
# High-level runners
# ---------------------------------------------------------------------------


def run_multi_seed_experiment(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig | None = None,
    out_dir: Path = Path("finetune_curves"),
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
    shots: tuple[int, ...] = DEFAULT_SHOTS,
    defer_min_samples: int | None = None,
    dist_archetype: str | None = None,
    dist_seed: int | None = None,
    dist_shots: tuple[int, ...] = DEFAULT_DIST_SHOTS,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    logger = setup_logger(out_dir)
    logger.info(
        "Running multi-seed fine-tuning curves | seeds=%s | shots=%s | defer_min_samples=%s",
        seeds,
        shots,
        defer_min_samples,
    )

    per_seed_dfs: list[pd.DataFrame] = []
    dist_rows: list[dict[str, Any]] = []
    target_dist_seed = dist_seed if dist_seed is not None else (seeds[0] if seeds else None)

    for seed in seeds:
        collect_this_seed = dist_archetype is not None and seed == target_dist_seed
        df_seed = run_seed_curves(
            train_df=train_df,
            test_df=test_df,
            ckpt_path=ckpt_path,
            finetune_cfg=finetune_cfg,
            out_dir=out_dir / "per_seed",
            seed=seed,
            shots=shots,
            logger=logger,
            defer_min_samples=defer_min_samples,
            dist_archetype=dist_archetype if collect_this_seed else None,
            dist_shots=dist_shots,
            dist_rows_sink=dist_rows if collect_this_seed else None,
        )
        per_seed_dfs.append(df_seed)

    agg_df = aggregate_seed_curves(per_seed_dfs, out_dir=out_dir)
    fig = plot_aggregated_curves(agg_df, out_path=out_dir / "finetune_curves_mean_std.png")
    logger.info("Saved aggregated curves to %s", out_dir / "curves_aggregated.csv")

    dist_df = pd.DataFrame(dist_rows) if dist_rows else None
    return {
        "per_seed": per_seed_dfs,
        "aggregated": agg_df,
        "figure": fig,
        "distributions": dist_df,
    }


def run_policy_comparison(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig | None = None,
    out_dir: Path = Path("finetune_curves_comparison"),
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
    shots: tuple[int, ...] = DEFAULT_SHOTS,
    defer_min_samples: int = 5,
    dist_archetype: str | None = "road_asphalt",
    dist_seed: int | None = 42,
    dist_shots: tuple[int, ...] = DEFAULT_DIST_SHOTS,
) -> dict[str, Any]:
    """Compare immediate fine-tuning (production UserTrainer) vs deferred cold-start (start@K)."""
    out_dir = Path(out_dir)
    logger = setup_logger(out_dir, name="eval_finetune_comparison")

    immediate_res = run_multi_seed_experiment(
        train_df=train_df,
        test_df=test_df,
        ckpt_path=ckpt_path,
        finetune_cfg=finetune_cfg,
        out_dir=out_dir / "immediate",
        seeds=seeds,
        shots=shots,
    )
    deferred_res = run_multi_seed_experiment(
        train_df=train_df,
        test_df=test_df,
        ckpt_path=ckpt_path,
        finetune_cfg=finetune_cfg,
        out_dir=out_dir / f"deferred_{defer_min_samples}",
        seeds=seeds,
        shots=shots,
        defer_min_samples=defer_min_samples,
    )

    summary_df, by_arch_df = compare_immediate_vs_deferred(
        immediate_res["aggregated"],
        deferred_res["aggregated"],
    )
    summary_df.to_csv(out_dir / "comparison_summary.csv", index=False)
    by_arch_df.to_csv(out_dir / "comparison_by_archetype.csv", index=False)

    grid_fig = plot_policy_comparison_grid(
        immediate_res["aggregated"],
        deferred_res["aggregated"],
        defer_min_samples=defer_min_samples,
        ncols=3,
        out_path=out_dir / "comparison_archetypes_3x3.png",
    )
    comp_fig = plot_policy_comparison(
        immediate_res["aggregated"],
        deferred_res["aggregated"],
        defer_min_samples=defer_min_samples,
        out_path=out_dir / "comparison_aggregated_summary.png",
    )
    logger.info(
        "Saved comparison to %s and %s",
        out_dir / "comparison_archetypes_3x3.png",
        out_dir / "comparison_aggregated_summary.png",
    )

    dist_df = None
    dist_fig = None
    if dist_archetype is not None:
        dist_csv = out_dir / f"distributions_{dist_archetype}.csv"
        dist_df = collect_rating_distributions(
            train_df=train_df,
            test_df=test_df,
            ckpt_path=ckpt_path,
            finetune_cfg=finetune_cfg,
            archetype=dist_archetype,
            shots=dist_shots,
            seed=dist_seed if dist_seed is not None else (seeds[0] if seeds else 42),
            out_csv=dist_csv,
        )
        if len(dist_df) > 0:
            dist_fig = plot_rating_distribution_shifts(
                dist_df,
                shots=dist_shots,
                out_path=out_dir / f"distributions_{dist_archetype}.png",
            )

    return {
        "immediate": immediate_res,
        "deferred": deferred_res,
        "summary": summary_df,
        "by_archetype": by_arch_df,
        "grid_figure": grid_fig,
        "figure": comp_fig,
        "distributions": dist_df,
        "distributions_figure": dist_fig,
    }
