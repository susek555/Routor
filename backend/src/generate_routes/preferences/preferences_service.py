from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.database import AsyncSessionLocal
from src.database.models import RouteRating
from src.database.query.route_ratings import get_route_ratings_by_user_and_seq_range
from src.generate_routes.data.generated_route_variant import GeneratedRouteVariant
from src.generate_routes.data.route_attributes import FEATURE_NAMES
from src.generate_routes.preferences.NN.celery_hooks import get_preferences_model_factory
from src.generate_routes.preferences.NN.config import FinetuneConfig
from src.generate_routes.preferences.NN.ranker import RouteRanker
from src.generate_routes.preferences.NN.storage import PreferencesModelFactory
from src.generate_routes.preferences.NN.trainer import (
    FinetuneResult,
    RatingRecord,
    UserTrainer,
    UserTrainingState,
)


@dataclass
class PreferencesService:
    """Application facade exposing route scoring and incremental fine-tuning."""

    model_factory: PreferencesModelFactory | None = None
    ranker: RouteRanker = field(default_factory=RouteRanker)
    finetune_config: FinetuneConfig = field(default_factory=FinetuneConfig)

    def _get_factory(self) -> PreferencesModelFactory:
        if self.model_factory is not None:
            return self.model_factory
        return get_preferences_model_factory()

    @staticmethod
    def _features_to_vector(features: dict[str, object]) -> np.ndarray:
        """Converts a JSONB features mapping into a float32 vector in FEATURE_NAMES order."""
        return np.asarray(
            [float(features.get(name, 0.0)) for name in FEATURE_NAMES],
            dtype=np.float32,
        )

    def _ratings_to_records(self, ratings: Sequence[RouteRating]) -> list[RatingRecord]:
        """Maps rated RouteRating ORM entities to RatingRecord items for UserTrainer."""
        records: list[RatingRecord] = []
        for row in ratings:
            if row.seq_num is None or row.rating is None:
                continue
            records.append(
                RatingRecord(
                    seq_num=int(row.seq_num),
                    feature_vec=self._features_to_vector(row.features),
                    rating=float(row.rating),
                )
            )
        return records

    async def score(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        variants: list[GeneratedRouteVariant],
    ) -> tuple[list[float], bool]:
        """Scores generated route variants; returns (scores, used_base_weights)."""
        if not variants:
            return [], True

        factory = self._get_factory()
        bundle = await factory.build_for_evaluation(session, user_id)
        scores = self.ranker.score(bundle.model, variants)
        return scores, bundle.used_base_weights

    def score_sync(
        self,
        user_id: uuid.UUID | None,
        variants: list[GeneratedRouteVariant],
    ) -> tuple[list[float], bool]:
        """Synchronous wrapper for Celery workers; returns (scores, used_base_weights)."""
        if not variants or user_id is None:
            return [0.0] * len(variants), True

        async def _run() -> tuple[list[float], bool]:
            async with AsyncSessionLocal() as session:
                try:
                    scores, used_base_weights = await self.score(
                        session=session,
                        user_id=user_id,
                        variants=variants,
                    )
                    await session.commit()
                    return scores, used_base_weights
                except Exception:
                    await session.rollback()
                    raise

        return asyncio.run(_run())

    async def tune(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
    ) -> FinetuneResult:
        """Runs incremental fine-tuning for a user and persists weights if trained."""
        factory = self._get_factory()
        bundle = await factory.build_for_training(session, user_id)

        replay_window = max(self.finetune_config.replay.window_size, 0)
        min_seq_num = (
            max(1, bundle.last_processed_seq - replay_window + 1)
            if bundle.last_processed_seq > 0 and replay_window > 0
            else None
        )

        ratings = await get_route_ratings_by_user_and_seq_range(
            session=session,
            user_id=user_id,
            min_seq_num=min_seq_num,
        )
        history = self._ratings_to_records(ratings)

        user_state = UserTrainingState(
            user_id=str(user_id),
            base_version=bundle.model.config.base_version,
            last_processed_seq=bundle.last_processed_seq,
            total_ratings_count=bundle.last_processed_seq,
        )

        trainer = UserTrainer(
            model=bundle.model,
            anchor_state_dict=bundle.anchor_state_dict,
            config=self.finetune_config,
        )
        result = trainer.tune(history=history, user_state=user_state)

        if result.trained:
            await factory.save_after_training(
                session=session,
                user_id=user_id,
                model=bundle.model,
                last_processed_seq=result.last_processed_seq,
            )

        return result

    def tune_sync(self, user_id: uuid.UUID) -> FinetuneResult:
        """Synchronous wrapper for Celery workers."""

        async def _run() -> FinetuneResult:
            async with AsyncSessionLocal() as session:
                try:
                    result = await self.tune(session=session, user_id=user_id)
                    if result.trained:
                        await session.commit()
                    return result
                except Exception:
                    await session.rollback()
                    raise

        return asyncio.run(_run())
