from __future__ import annotations

import json
import logging
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
from src.generate_routes.preferences.NN.config import PreferencesNetworkConfig
from src.generate_routes.preferences.NN.network import (
    PreferencesNetwork,
    clone_state_dict_cpu,
)
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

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
class TrainConfig:
    lr: float = 1e-3
    weight_decay: float = 1e-4
    batch_size: int = 64
    epochs: int = 200
    patience: int = 25
    min_delta: float = 1e-6
    log_every: int = 10
    seed: int = 42


def setup_logger(out_dir: Path, name: str = "train_base_model") -> logging.Logger:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if not logger.handlers:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

        file_handler = logging.FileHandler(out_dir / "train.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def load_melted_splits(
    splits_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    splits_dir = Path(splits_dir)
    train_df = pd.read_csv(splits_dir / "train_melted.csv")
    val_df = pd.read_csv(splits_dir / "val_melted.csv")
    test_df = pd.read_csv(splits_dir / "test_melted.csv")
    route_splits_path = splits_dir / "route_splits.json"
    route_splits = json.loads(route_splits_path.read_text(encoding="utf-8")) if route_splits_path.exists() else {}
    return train_df, val_df, test_df, route_splits


def melted_to_xy(df: pd.DataFrame, feature_cols: list[str]) -> tuple[torch.Tensor, torch.Tensor]:
    missing = [c for c in feature_cols + ["rating"] if c not in df.columns]
    if missing:
        raise ValueError(f"Missing columns in dataframe: {missing}")

    x = torch.from_numpy(df[feature_cols].to_numpy(dtype=np.float32))
    y = torch.from_numpy(df["rating"].to_numpy(dtype=np.float32))
    return x, y


def evaluate_model(
    model: PreferencesNetwork,
    df: pd.DataFrame,
    feature_cols: list[str],
    criterion: nn.Module,
) -> dict[str, Any]:
    x, y = melted_to_xy(df, feature_cols)
    model.eval()
    with torch.no_grad():
        pred = model(x)
        loss = float(criterion(pred, y).item())

    pred_np = pred.numpy()
    y_np = y.numpy()
    err = pred_np - y_np
    rmse = float(np.sqrt(np.mean(err**2)))
    mae = float(np.mean(np.abs(err)))

    per_arch_rmse: dict[str, float] = {}
    if "archetype" in df.columns:
        for arch, grp in df.assign(pred=pred_np).groupby("archetype", sort=True):
            per_arch_rmse[str(arch)] = float(np.sqrt(np.mean((grp["pred"].to_numpy() - grp["rating"].to_numpy()) ** 2)))

    return {
        "loss": loss,
        "rmse": rmse,
        "mae": mae,
        "per_arch_rmse": per_arch_rmse,
        "preds": pred_np,
    }


def train_base_model(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
    feature_cols: list[str],
    net_config: PreferencesNetworkConfig,
    train_config: TrainConfig,
    out_dir: Path,
) -> dict[str, Any]:
    device = torch.device("cpu")
    out_dir = Path(out_dir)
    logger = setup_logger(out_dir)
    set_seed(train_config.seed)

    logger.info(
        "Starting base model training on %s | train_rows=%d | val_rows=%d | test_rows=%d | features=%d",
        device,
        len(train_df),
        len(val_df),
        len(test_df),
        len(feature_cols),
    )
    logger.info("TrainConfig: %s", asdict(train_config))

    x_tr, y_tr = melted_to_xy(train_df, feature_cols)
    x_va, y_va = melted_to_xy(val_df, feature_cols)

    generator = torch.Generator(device="cpu").manual_seed(train_config.seed)
    train_loader = DataLoader(
        TensorDataset(x_tr, y_tr),
        batch_size=train_config.batch_size,
        shuffle=True,
        generator=generator,
    )

    model = PreferencesNetwork(net_config).to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=train_config.lr,
        weight_decay=train_config.weight_decay,
    )
    criterion = nn.MSELoss()

    best_val_loss = float("inf")
    best_epoch = 0
    best_state = clone_state_dict_cpu(model)
    stale_epochs = 0
    history: list[dict[str, float]] = []

    for epoch in range(1, train_config.epochs + 1):
        model.train()  # PreferencesNetwork.__init__ sets self.eval()
        batch_losses: list[float] = []

        for xb, yb in train_loader:
            optimizer.zero_grad(set_to_none=True)
            pred = model(xb)
            loss = criterion(pred, yb)
            loss.backward()
            optimizer.step()
            batch_losses.append(float(loss.item()))

        model.eval()
        with torch.no_grad():
            val_pred = model(x_va)
            val_loss = float(criterion(val_pred, y_va).item())

        train_loss = float(np.mean(batch_losses))
        train_rmse = float(np.sqrt(train_loss))
        val_rmse = float(np.sqrt(val_loss))

        improved = val_loss < best_val_loss - train_config.min_delta
        if improved:
            best_val_loss = val_loss
            best_epoch = epoch
            best_state = clone_state_dict_cpu(model)
            stale_epochs = 0
        else:
            stale_epochs += 1

        history.append(
            {
                "epoch": float(epoch),
                "train_mse": train_loss,
                "train_rmse": train_rmse,
                "val_mse": val_loss,
                "val_rmse": val_rmse,
                "stale_epochs": float(stale_epochs),
            }
        )

        should_log = (
            train_config.log_every <= 0
            or epoch == 1
            or epoch % train_config.log_every == 0
            or improved
            or stale_epochs >= train_config.patience
        )
        if should_log:
            marker = " *BEST*" if improved else ""
            logger.info(
                "Epoch %03d/%03d | train_mse=%.5f (rmse=%.4f) | val_mse=%.5f (rmse=%.4f) | stale=%d/%d%s",
                epoch,
                train_config.epochs,
                train_loss,
                train_rmse,
                val_loss,
                val_rmse,
                stale_epochs,
                train_config.patience,
                marker,
            )

        if stale_epochs >= train_config.patience:
            logger.info(
                "Early stopping triggered at epoch %d (best_epoch=%d, best_val_rmse=%.4f)",
                epoch,
                best_epoch,
                float(np.sqrt(best_val_loss)),
            )
            break

    model.load_state_dict(best_state)
    model.eval()

    mean_baseline = float(train_df["rating"].mean())
    val_eval = evaluate_model(model, val_df, feature_cols, criterion)
    test_eval = evaluate_model(model, test_df, feature_cols, criterion)

    val_base_rmse = float(np.sqrt(np.mean((val_df["rating"].to_numpy(dtype=np.float32) - mean_baseline) ** 2)))
    test_base_rmse = float(np.sqrt(np.mean((test_df["rating"].to_numpy(dtype=np.float32) - mean_baseline) ** 2)))

    ckpt_path = out_dir / "base_preferences_network.pt"
    torch.save(
        {
            "model_type": "base_shared_preferences_network",
            "device": "cpu",
            "best_epoch": best_epoch,
            "feature_cols": list(feature_cols),
            "archetype_cols": list(ARCHETYPE_COLS),
            "net_config": (asdict(net_config) if hasattr(net_config, "__dataclass_fields__") else net_config),
            "train_config": asdict(train_config),
            "mean_rating_baseline": mean_baseline,
            "state_dict": best_state,
        },
        ckpt_path,
    )

    history_df = pd.DataFrame(history)
    history_df.to_csv(out_dir / "training_history.csv", index=False)

    metrics_summary = {
        "best_epoch": best_epoch,
        "epochs_ran": len(history),
        "mean_rating_baseline": mean_baseline,
        "val_baseline_rmse": val_base_rmse,
        "test_baseline_rmse": test_base_rmse,
        "val_mse": val_eval["loss"],
        "val_rmse": val_eval["rmse"],
        "val_mae": val_eval["mae"],
        "test_mse": test_eval["loss"],
        "test_rmse": test_eval["rmse"],
        "test_mae": test_eval["mae"],
        "val_per_arch_rmse": val_eval["per_arch_rmse"],
        "test_per_arch_rmse": test_eval["per_arch_rmse"],
        "checkpoint_path": str(ckpt_path),
    }
    (out_dir / "metrics.json").write_text(json.dumps(metrics_summary, indent=2), encoding="utf-8")

    print(
        "Finished | best_epoch=%d/%d | val_rmse=%.4f (base=%.4f) | test_rmse=%.4f (base=%.4f)",
        best_epoch,
        len(history),
        val_eval["rmse"],
        val_base_rmse,
        test_eval["rmse"],
        test_base_rmse,
    )
    print("Saved checkpoint to %s", ckpt_path)

    return {
        "model": model,
        "history": history_df,
        "metrics": metrics_summary,
        "val_preds": val_eval["preds"],
        "test_preds": test_eval["preds"],
    }
