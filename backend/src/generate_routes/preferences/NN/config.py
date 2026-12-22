from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from src.generate_routes.data.route_attributes import FEATURE_NAMES


class LossKind(StrEnum):
    """Supported task loss functions for user fine-tuning."""

    HUBER = "huber"
    MSE = "mse"
    MAE = "mae"


@dataclass(frozen=True)
class PreferencesNetworkConfig:
    """Architecture and feature-contract settings for PreferencesNetwork."""

    in_features: int = len(FEATURE_NAMES)
    hidden_dim: int = 16
    dropout: float = 0.1
    base_version: str = "base-v1"
    feature_cols: tuple[str, ...] = FEATURE_NAMES


@dataclass(frozen=True)
class L2SPConfig:
    """L2 starting-point regularization against base weights."""

    weight: float = 5e-4
    include_skip_bias: bool = False


@dataclass(frozen=True)
class ReplayConfig:
    """Replay window settings for incremental fine-tuning."""

    window_size: int = 24
    min_new_batch_to_train: int = 1


@dataclass(frozen=True)
class RegimeLRConfig:
    """Per-regime learning-rate multipliers relative to base_lr."""

    skip_only_skip: float = 1.5
    head_skip: float = 1.2
    head_mlp_last: float = 0.75
    full_skip: float = 0.9
    full_mlp: float = 0.35


@dataclass(frozen=True)
class FinetuneConfig:
    """Hyperparameters for incremental user fine-tuning."""

    epochs: int = 30
    batch_size: int = 8
    base_lr: float = 2.5e-3
    loss_kind: LossKind = LossKind.MSE
    huber_beta: float = 0.5
    grad_clip_norm: float = 0.5
    max_steps: int | None = None
    device: str = "cpu"
    shuffle_replay: bool = True
    seed: int | None = None
    min_samples_to_train_skip_only: int = 1
    min_samples_to_train_skip_plus_mlp_head: int = 4
    min_samples_to_train_full_model: int = 14
    l2_sp: L2SPConfig = field(default_factory=L2SPConfig)
    replay: ReplayConfig = field(default_factory=ReplayConfig)
    regime_lr: RegimeLRConfig = field(default_factory=RegimeLRConfig)
