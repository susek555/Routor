from dataclasses import replace

import numpy as np
import pytest
import torch
from src.generate_routes.data.route_attributes import FEATURE_NAMES
from src.generate_routes.preferences.NN.config import (
    FinetuneConfig,
    LossKind,
    PreferencesNetworkConfig,
)
from src.generate_routes.preferences.NN.network import (
    PreferencesNetwork,
    clone_state_dict_cpu,
)
from src.generate_routes.preferences.NN.trainer import (
    FinetuneResult,
    RatingRecord,
    TrainingRegime,
    UserTrainer,
    UserTrainingState,
)


@pytest.fixture
def network_config():
    """Creates a deterministic PreferencesNetworkConfig for trainer tests."""
    return PreferencesNetworkConfig(
        in_features=len(FEATURE_NAMES),
        hidden_dim=16,
        dropout=0.0,
    )


@pytest.fixture
def trainer_bundle(network_config):
    """Creates a PreferencesNetwork, anchor state dict, and default FinetuneConfig."""
    model = PreferencesNetwork(network_config)
    anchor = clone_state_dict_cpu(model)
    config = FinetuneConfig(
        device="cpu",
        epochs=2,
        batch_size=2,
        seed=42,
        min_samples_to_train_skip_only=1,
        min_samples_to_train_skip_plus_mlp_head=5,
        min_samples_to_train_full_model=10,
    )
    return model, anchor, config


def _make_records(count: int, start_seq: int = 1, dim: int = len(FEATURE_NAMES)) -> list[RatingRecord]:
    """Creates deterministic RatingRecord items with sequential seq_num values."""
    records: list[RatingRecord] = []
    for i in range(count):
        vec = np.full(dim, 0.1 * (i + 1), dtype=np.float32)
        records.append(RatingRecord(seq_num=start_seq + i, feature_vec=vec, rating=float(3 + (i % 3))))
    return records


class TestUserTrainerRegimesAndLoss:
    def test_resolve_regime_thresholds(self, trainer_bundle):
        """Maps total ratings count to progressive unfreezing regimes."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(
            base_cfg,
            min_samples_to_train_skip_only=3,
            min_samples_to_train_skip_plus_mlp_head=6,
            min_samples_to_train_full_model=10,
        )
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        assert trainer.resolve_regime(0) == TrainingRegime.COLD_START
        assert trainer.resolve_regime(2) == TrainingRegime.COLD_START
        assert trainer.resolve_regime(3) == TrainingRegime.SKIP_ONLY
        assert trainer.resolve_regime(5) == TrainingRegime.SKIP_ONLY
        assert trainer.resolve_regime(6) == TrainingRegime.SKIP_PLUS_MLP_HEAD
        assert trainer.resolve_regime(9) == TrainingRegime.SKIP_PLUS_MLP_HEAD
        assert trainer.resolve_regime(10) == TrainingRegime.FULL_MODEL

    def test_build_optimizer_freezes_and_unfreezes_expected_modules(self, trainer_bundle):
        """Configures trainable parameters and AdamW groups for each training regime."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(
            base_cfg,
            min_samples_to_train_skip_only=2,
            min_samples_to_train_skip_plus_mlp_head=5,
            min_samples_to_train_full_model=8,
        )
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        opt_cold, regime_cold = trainer._build_optimizer(1, cfg)
        assert opt_cold is None
        assert regime_cold == TrainingRegime.COLD_START
        assert all(not p.requires_grad for p in model.parameters())

        opt_skip, regime_skip = trainer._build_optimizer(3, cfg)
        assert opt_skip is not None
        assert regime_skip == TrainingRegime.SKIP_ONLY
        assert all(p.requires_grad for p in model.skip.parameters())
        assert all(not p.requires_grad for p in model.mlp.parameters())

        opt_head, regime_head = trainer._build_optimizer(6, cfg)
        assert opt_head is not None
        assert regime_head == TrainingRegime.SKIP_PLUS_MLP_HEAD
        assert all(p.requires_grad for p in model.skip.parameters())
        assert all(p.requires_grad for p in model.mlp[-1].parameters())
        assert all(not p.requires_grad for p in model.mlp[0].parameters())

        opt_full, regime_full = trainer._build_optimizer(10, cfg)
        assert opt_full is not None
        assert regime_full == TrainingRegime.FULL_MODEL
        assert all(p.requires_grad for p in model.parameters())

    @pytest.mark.parametrize(
        ("loss_kind", "expected_cls"),
        [
            (LossKind.HUBER, torch.nn.SmoothL1Loss),
            (LossKind.MSE, torch.nn.MSELoss),
            (LossKind.MAE, torch.nn.L1Loss),
        ],
    )
    def test_build_loss_caches_criterion_instances(self, trainer_bundle, loss_kind, expected_cls):
        """Instantiates and caches the requested loss function."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(base_cfg, loss_kind=loss_kind)
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        first = trainer._build_loss(cfg)
        second = trainer._build_loss(cfg)

        assert isinstance(first, expected_cls)
        assert first is second


class TestUserTrainerReplayAndL2SP:
    def test_build_replay_records_combines_window_and_new_records(self, trainer_bundle):
        """Selects up to K prior records plus all new records above last_processed_seq."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(base_cfg, replay=replace(base_cfg.replay, window_size=2))
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        history = _make_records(6, start_seq=1)
        selected, new_count, next_seq = trainer._build_replay_records(
            history=history,
            last_processed_seq=4,
            cfg=cfg,
        )

        assert [r.seq_num for r in selected] == [3, 4, 5, 6]
        assert new_count == 2
        assert next_seq == 6

    def test_build_replay_records_returns_empty_when_no_new_records(self, trainer_bundle):
        """Returns empty selection when no ratings have seq_num greater than last_processed_seq."""
        model, anchor, cfg = trainer_bundle
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        history = _make_records(3, start_seq=1)
        selected, new_count, next_seq = trainer._build_replay_records(
            history=history,
            last_processed_seq=3,
            cfg=cfg,
        )

        assert selected == []
        assert new_count == 0
        assert next_seq == 3

    def test_compute_l2_sp_loss_respects_skip_bias_flag(self, trainer_bundle):
        """Computes positive L2-SP penalty and excludes skip.bias when include_skip_bias=False."""
        model, anchor, base_cfg = trainer_bundle
        trainer_bundle_cfg = replace(
            base_cfg,
            l2_sp=replace(base_cfg.l2_sp, weight=0.5, include_skip_bias=False),
        )
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=trainer_bundle_cfg)
        trainer._build_optimizer(total_ratings_count=10, cfg=trainer_bundle_cfg)

        with torch.no_grad():
            model.skip.bias.fill_(5.0)
        loss_without_bias = trainer._compute_l2_sp_loss(trainer_bundle_cfg)
        assert loss_without_bias.item() == pytest.approx(0.0)

        cfg_with_bias = replace(
            trainer_bundle_cfg,
            l2_sp=replace(trainer_bundle_cfg.l2_sp, include_skip_bias=True),
        )
        loss_with_bias = trainer._compute_l2_sp_loss(cfg_with_bias)
        assert loss_with_bias.item() > 0.0


class TestUserTrainerTune:
    def test_tune_skips_training_in_cold_start_regime(self, trainer_bundle):
        """Returns trained=False and leaves model in eval mode when regime is COLD_START."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(base_cfg, min_samples_to_train_skip_only=5)
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        state = UserTrainingState(user_id="u-1", base_version="v1", last_processed_seq=0, total_ratings_count=1)
        result = trainer.tune(_make_records(1, start_seq=1), state)

        assert isinstance(result, FinetuneResult)
        assert result.trained is False
        assert result.regime == TrainingRegime.COLD_START
        assert result.steps_used == 0
        assert result.history == []
        assert model.training is False

    def test_tune_runs_incremental_steps_and_respects_max_steps(self, trainer_bundle):
        """Trains on new records, records history, honors max_steps, and restores eval mode."""
        model, anchor, base_cfg = trainer_bundle
        cfg = replace(base_cfg, epochs=5, batch_size=1, max_steps=3, grad_clip_norm=1.0)
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        state = UserTrainingState(user_id="u-1", base_version="v1", last_processed_seq=0, total_ratings_count=4)
        result = trainer.tune(_make_records(4, start_seq=1), state)

        assert result.trained is True
        assert result.steps_used == 3
        assert result.last_processed_seq == 4
        assert result.samples_used == 4
        assert len(result.history) >= 1
        assert model.training is False
        assert not torch.equal(result.state_dict["skip.bias"], anchor["skip.bias"])

    def test_records_to_loader_raises_on_feature_dim_mismatch(self, trainer_bundle):
        """Raises ValueError including seq_num when record feature_vec length mismatches config."""
        model, anchor, cfg = trainer_bundle
        trainer = UserTrainer(model=model, anchor_state_dict=anchor, config=cfg)

        bad_record = RatingRecord(
            seq_num=9,
            feature_vec=np.zeros(len(FEATURE_NAMES) + 1, dtype=np.float32),
            rating=4.0,
        )

        with pytest.raises(ValueError, match="seq_num=9"):
            trainer._records_to_loader([bad_record], expected_dim=len(FEATURE_NAMES), cfg=cfg)
