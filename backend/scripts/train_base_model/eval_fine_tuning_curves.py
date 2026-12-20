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
from src.generate_routes.preferences.NN.config import FinetuneConfig, PreferencesNetworkConfig
from src.generate_routes.preferences.NN.network import PreferencesNetwork
from src.generate_routes.preferences.NN.trainer import (
    FinetuneResult,
    RatingRecord,
    UserTrainer,
    UserTrainingState,
)

DEFAULT_SHOTS: tuple[int, ...] = (0, 3, 6, 10, 15, 20, 25, 30, 40, 50)
DEFAULT_SEEDS: tuple[int, ...] = (42, 43, 44, 45, 46)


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


def _df_to_records(df: pd.DataFrame, feature_cols: list[str]) -> list[RatingRecord]:
    feats = df[feature_cols].to_numpy(dtype=np.float32)
    ratings = df["rating"].to_numpy(dtype=np.float32)
    return [RatingRecord(seq_num=idx + 1, feature_vec=feats[idx], rating=float(ratings[idx])) for idx in range(len(df))]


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
    base_ft_cfg: FinetuneConfig,
    seed: int,
) -> UserTrainer:
    ft_cfg = replace(base_ft_cfg, device="cpu", seed=seed)

    model = PreferencesNetwork(net_cfg)
    model.load_state_dict(copy.deepcopy(base_state))
    anchor = {k: v.detach().cpu().clone() for k, v in base_state.items()}
    return UserTrainer(model=model, anchor_state_dict=anchor, config=ft_cfg)


def run_seed_curves(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig,
    out_dir: Path,
    seed: int,
    shots: tuple[int, ...] = DEFAULT_SHOTS,
    logger: logging.Logger | None = None,
) -> pd.DataFrame:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = logger or setup_logger(out_dir)

    base_model, base_state, feature_cols, base_version = load_base_checkpoint(ckpt_path)
    net_cfg = base_model.config

    ordered_shots = sorted(set(int(s) for s in shots))
    max_shot = max(ordered_shots)
    archetypes = sorted(train_df["archetype"].unique())

    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []

    for arch in archetypes:
        arch_train = train_df[train_df["archetype"] == arch].copy()
        if "route_id" in arch_train.columns:
            arch_train = arch_train.drop_duplicates(subset=["route_id"])
        arch_train = arch_train.iloc[rng.permutation(len(arch_train))].reset_index(drop=True)

        arch_test = test_df[test_df["archetype"] == arch].copy()
        if "route_id" in arch_test.columns:
            arch_test = arch_test.drop_duplicates(subset=["route_id"])

        if len(arch_train) < max_shot:
            log.warning(
                "seed=%d | arch=%s | only %d train routes (requested %d)", seed, arch, len(arch_train), max_shot
            )

        all_records = _df_to_records(arch_train, feature_cols)
        trainer = _build_trainer_for_seed(base_state, net_cfg, finetune_cfg, seed=seed)
        state = UserTrainingState(
            user_id=f"arch_{arch}_seed_{seed}",
            base_version=base_version,
            last_processed_seq=0,
            total_ratings_count=0,
        )

        prev_k = 0
        last_result: FinetuneResult | None = None

        for target_k in ordered_shots:
            k_eff = min(target_k, len(all_records))
            if k_eff > prev_k:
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
                    "trained": bool(last_result.trained) if last_result else False,
                    "regime": str(last_result.regime) if last_result else "cold_start",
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
    seed_csv = out_dir / f"curves_seed_{seed}.csv"
    df_seed.to_csv(seed_csv, index=False)

    seed_payload = {
        "seed": seed,
        "checkpoint_path": str(ckpt_path),
        "shots": list(ordered_shots),
        "finetune_config": asdict(finetune_cfg) if hasattr(finetune_cfg, "__dataclass_fields__") else str(finetune_cfg),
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
    for ax in axes_flat[-ncols:]:
        ax.set_xlabel("Routes used for fine-tuning (shots)")

    fig.tight_layout()
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150)
    return fig


def run_multi_seed_experiment(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ckpt_path: Path,
    finetune_cfg: FinetuneConfig,
    out_dir: Path,
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
    shots: tuple[int, ...] = DEFAULT_SHOTS,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    logger = setup_logger(out_dir)
    logger.info("Running multi-seed fine-tuning curves | seeds=%s | shots=%s", seeds, shots)

    per_seed_dfs: list[pd.DataFrame] = []
    for seed in seeds:
        df_seed = run_seed_curves(
            train_df=train_df,
            test_df=test_df,
            ckpt_path=ckpt_path,
            finetune_cfg=finetune_cfg,
            out_dir=out_dir / "per_seed",
            seed=seed,
            shots=shots,
            logger=logger,
        )
        per_seed_dfs.append(df_seed)

    agg_df = aggregate_seed_curves(per_seed_dfs, out_dir=out_dir)
    fig = plot_aggregated_curves(agg_df, out_path=out_dir / "finetune_curves_mean_std.png")
    logger.info("Saved aggregated curves to %s", out_dir / "curves_aggregated.csv")

    return {
        "per_seed": per_seed_dfs,
        "aggregated": agg_df,
        "figure": fig,
    }
