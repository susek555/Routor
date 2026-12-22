from __future__ import annotations

from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from src.generate_routes.preferences.NN.config import (
    FinetuneConfig,
    LossKind,
)
from src.generate_routes.preferences.NN.network import PreferencesNetwork, clone_state_dict_cpu


@dataclass(frozen=True)
class RatingRecord:
    """Single user rating record without GPS traces."""

    seq_num: int
    feature_vec: np.ndarray
    rating: float


class TrainingRegime(StrEnum):
    """Progressive unfreezing regimes for incremental user fine-tuning."""

    COLD_START = "cold_start"
    SKIP_ONLY = "skip_only"
    SKIP_PLUS_MLP_HEAD = "skip_plus_mlp_head"
    FULL_MODEL = "full_model"


@dataclass(frozen=True)
class UserTrainingState:
    """Persisted training cursor and counters for a user."""

    user_id: str
    base_version: str
    last_processed_seq: int = 0
    total_ratings_count: int = 0


@dataclass(frozen=True)
class FinetuneResult:
    """Result of a single incremental fine-tuning step."""

    trained: bool
    regime: TrainingRegime
    state_dict: dict[str, torch.Tensor]
    last_processed_seq: int
    total_ratings_count: int
    samples_used: int
    steps_used: int
    history: list[dict[str, float]]


@dataclass(frozen=True)
class _ModuleLR:
    module: nn.Module
    lr_scale: float


@dataclass
class UserTrainer:
    """Runner for incremental user fine-tuning anchored to base checkpoint weights."""

    model: PreferencesNetwork
    anchor_state_dict: dict[str, torch.Tensor]
    config: FinetuneConfig = field(default_factory=FinetuneConfig)

    def __post_init__(self) -> None:
        self.device = torch.device(self.config.device)
        self.model.to(self.device)
        self.model.eval()
        self._loss_cache: dict[tuple[LossKind, float], nn.Module] = {}

    @contextmanager
    def _training_mode(self):
        """Switch model to train mode for a training block and restore eval mode on exit."""
        self.model.train()
        try:
            yield self.model
        finally:
            self.model.eval()

    def _build_loss(self, cfg: FinetuneConfig) -> nn.Module:
        """Instantiate and cache the configured task loss."""
        loss_kind = LossKind(cfg.loss_kind)
        cache_key = (loss_kind, float(cfg.huber_beta))
        cached = self._loss_cache.get(cache_key)
        if cached is not None:
            return cached

        if loss_kind == LossKind.HUBER:
            criterion: nn.Module = nn.SmoothL1Loss(beta=cfg.huber_beta)
        elif loss_kind == LossKind.MSE:
            criterion = nn.MSELoss()
        elif loss_kind == LossKind.MAE:
            criterion = nn.L1Loss()
        else:
            raise ValueError(f"Unsupported loss_kind: {cfg.loss_kind}")

        self._loss_cache[cache_key] = criterion
        return criterion

    def resolve_regime(self, total_ratings_count: int) -> TrainingRegime:
        """Map total rating count N to the fine-tuning regime."""
        cfg = self.config
        if total_ratings_count < cfg.min_samples_to_train_skip_only:
            return TrainingRegime.COLD_START
        if total_ratings_count < cfg.min_samples_to_train_skip_plus_mlp_head:
            return TrainingRegime.SKIP_ONLY
        if total_ratings_count < cfg.min_samples_to_train_full_model:
            return TrainingRegime.SKIP_PLUS_MLP_HEAD
        return TrainingRegime.FULL_MODEL

    def _freeze_all(self) -> None:
        """Freeze all model parameters before configuring a regime."""
        for param in self.model.parameters():
            param.requires_grad_(False)

    def _build_optimizer(
        self,
        total_ratings_count: int,
        cfg: FinetuneConfig,
    ) -> tuple[torch.optim.Optimizer | None, TrainingRegime]:
        """Freeze all parameters, unfreeze the regime-specific subset, and return AdamW."""
        regime = self.resolve_regime(total_ratings_count)
        self._freeze_all()

        lr_cfg = cfg.regime_lr
        match regime:
            case TrainingRegime.COLD_START:
                return None, regime
            case TrainingRegime.SKIP_ONLY:
                targets = [_ModuleLR(self.model.skip, lr_cfg.skip_only_skip)]
            case TrainingRegime.SKIP_PLUS_MLP_HEAD:
                targets = [
                    _ModuleLR(self.model.skip, lr_cfg.head_skip),
                    _ModuleLR(self.model.mlp[-1], lr_cfg.head_mlp_last),
                ]
            case TrainingRegime.FULL_MODEL:
                targets = [
                    _ModuleLR(self.model.skip, lr_cfg.full_skip),
                    _ModuleLR(self.model.mlp, lr_cfg.full_mlp),
                ]

        param_groups = []
        for target in targets:
            params = list(target.module.parameters())
            for param in params:
                param.requires_grad_(True)
            if params:
                param_groups.append(
                    {
                        "params": params,
                        "lr": cfg.base_lr * target.lr_scale,
                        "weight_decay": 0.0,
                    }
                )

        if not param_groups:
            return None, regime

        return torch.optim.AdamW(param_groups), regime

    def _compute_l2_sp_loss(self, cfg: FinetuneConfig) -> torch.Tensor:
        """Compute L2 starting-point penalty against anchor weights theta_0."""
        l2_sp = cfg.l2_sp
        if l2_sp.weight <= 0.0:
            return torch.tensor(0.0, device=self.device)

        total: torch.Tensor | None = None
        for name, param in self.model.named_parameters():
            if not param.requires_grad:
                continue
            if not l2_sp.include_skip_bias and name == "skip.bias":
                continue
            anchor = self.anchor_state_dict.get(name)
            if anchor is None:
                continue
            anchor_device = anchor.to(device=param.device, dtype=param.dtype)
            term = (param - anchor_device).pow(2).sum()
            total = term if total is None else total + term

        if total is None:
            return torch.tensor(0.0, device=self.device)
        return l2_sp.weight * total

    def _build_replay_records(
        self,
        history: Sequence[RatingRecord],
        last_processed_seq: int,
        cfg: FinetuneConfig,
    ) -> tuple[list[RatingRecord], int, int]:
        """
        Select records for incremental training: new records (> last_processed_seq)
        plus up to K most recent records from prior history.

        Returns (selected_records, new_records_count, next_last_processed_seq).
        """
        ordered = sorted(history, key=lambda r: r.seq_num)
        if not ordered:
            return [], 0, last_processed_seq

        max_seq_seen = max(last_processed_seq, ordered[-1].seq_num)
        new_records = [r for r in ordered if r.seq_num > last_processed_seq]
        if not new_records:
            return [], 0, max_seq_seen

        prior_records = [r for r in ordered if r.seq_num <= last_processed_seq]
        k = max(cfg.replay.window_size, 0)
        replay_slice = prior_records[-k:] if k > 0 else []

        by_seq = {r.seq_num: r for r in replay_slice}
        for r in new_records:
            by_seq[r.seq_num] = r

        selected = [by_seq[seq] for seq in sorted(by_seq)]
        return selected, len(new_records), max_seq_seen

    def _records_to_loader(
        self,
        records: Sequence[RatingRecord],
        expected_dim: int,
        cfg: FinetuneConfig,
        generator: torch.Generator | None = None,
    ) -> DataLoader:
        vectors: list[np.ndarray] = []
        targets: list[float] = []

        for rec in records:
            arr = np.asarray(rec.feature_vec, dtype=np.float32).reshape(-1)
            if arr.shape[0] != expected_dim:
                raise ValueError(
                    f"Feature dim mismatch at seq_num={rec.seq_num}: expected {expected_dim}, got {arr.shape[0]}"
                )
            vectors.append(arr)
            targets.append(float(rec.rating))

        x_tensor = torch.from_numpy(np.stack(vectors, axis=0))
        y_tensor = torch.tensor(targets, dtype=torch.float32)
        dataset = TensorDataset(x_tensor, y_tensor)
        effective_batch = min(max(cfg.batch_size, 1), len(records))
        return DataLoader(
            dataset,
            batch_size=effective_batch,
            shuffle=cfg.shuffle_replay,
            generator=generator,
        )

    def tune(
        self,
        history: Sequence[RatingRecord],
        user_state: UserTrainingState,
    ) -> FinetuneResult:
        """Run one incremental fine-tuning pass for a user."""
        feature_cols = tuple(self.model.config.feature_cols)
        expected_dim = len(feature_cols)
        total_ratings_count = max(user_state.total_ratings_count, len(history))
        cfg = self.config

        selected, new_count, next_seq = self._build_replay_records(
            history=history,
            last_processed_seq=user_state.last_processed_seq,
            cfg=cfg,
        )

        optimizer, regime = self._build_optimizer(
            total_ratings_count=total_ratings_count,
            cfg=cfg,
        )

        if optimizer is None or new_count < cfg.replay.min_new_batch_to_train or not selected:
            return FinetuneResult(
                trained=False,
                regime=regime,
                state_dict=clone_state_dict_cpu(self.model),
                last_processed_seq=next_seq,
                total_ratings_count=total_ratings_count,
                samples_used=len(selected),
                steps_used=0,
                history=[],
            )

        criterion = self._build_loss(cfg)

        generator = None
        if cfg.seed is not None:
            generator = torch.Generator(device="cpu")
            generator.manual_seed(cfg.seed + next_seq)

        loader = self._records_to_loader(
            records=selected,
            expected_dim=expected_dim,
            cfg=cfg,
            generator=generator,
        )

        steps_used = 0
        train_history: list[dict[str, float]] = []

        with self._training_mode():
            for epoch in range(1, cfg.epochs + 1):
                if cfg.max_steps is not None and steps_used >= cfg.max_steps:
                    break

                epoch_loss = 0.0
                epoch_steps = 0

                for batch_x, batch_y in loader:
                    if cfg.max_steps is not None and steps_used >= cfg.max_steps:
                        break

                    x = batch_x.to(device=self.device, dtype=torch.float32)
                    y = batch_y.to(device=self.device, dtype=torch.float32).view(-1)

                    optimizer.zero_grad(set_to_none=True)
                    preds = self.model(x)
                    task_loss = criterion(preds, y)
                    sp_loss = self._compute_l2_sp_loss(cfg)
                    loss = task_loss + sp_loss

                    loss.backward()
                    if cfg.grad_clip_norm > 0.0:
                        torch.nn.utils.clip_grad_norm_(self.model.parameters(), cfg.grad_clip_norm)
                    optimizer.step()

                    epoch_loss += float(loss.detach().cpu().item())
                    epoch_steps += 1
                    steps_used += 1

                if epoch_steps > 0:
                    train_history.append(
                        {
                            "epoch": float(epoch),
                            "loss": epoch_loss / epoch_steps,
                            "steps": float(steps_used),
                        }
                    )

        return FinetuneResult(
            trained=True,
            regime=regime,
            state_dict=clone_state_dict_cpu(self.model),
            last_processed_seq=next_seq,
            total_ratings_count=total_ratings_count,
            samples_used=len(selected),
            steps_used=steps_used,
            history=train_history,
        )
