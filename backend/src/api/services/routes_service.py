import logging
import uuid

from kombu.exceptions import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.data.task_payload import TaskPayload
from src.api.exceptions.exceptions import ServiceUnavailableError, RouteVariantNotFoundError
from src.database.database import DbSession
from src.database.query.route import delete_route_variants_by_task_id, get_route_variant_by_id
from src.database.query.route_ratings import create_route_rating_from_variant, get_latest_seq_num_for_user, get_route_rating_by_id, update_route_rating_by_id
from src.generate_routes.task import generate_route_task

logger = logging.getLogger(__name__)


class RouteService:
    @staticmethod
    def dispatch(payload: TaskPayload, user_id: uuid.UUID | str) -> str:
        """Schedules route generation with user context included in the task payload."""
        logger.info(f"Scheduling route generation for user {user_id}...")
        task_data = payload.model_dump(mode="json")
        task_data["user_id"] = str(user_id)

        try:
            task = generate_route_task.delay(task_data)
            logger.info(f"Route task {task.id} scheduled for user {user_id}.")
            return task.id
        except OperationalError as exc:
            logger.error(f"Celery broker unavailable: {exc}")
            raise ServiceUnavailableError("Message broker is unreachable.") from exc

    @staticmethod
    async def pick(
        variant_id: uuid.UUID | str,
        db: AsyncSession,
        user_id: uuid.UUID | None = None,
    ) -> str:
        """Creates a pending RouteRating from a RouteVariant and returns its UUID."""
        variant_uuid = variant_id if isinstance(variant_id, uuid.UUID) else uuid.UUID(variant_id)

        variant = await get_route_variant_by_id(
            session=db,
            variant_id=variant_uuid,
            user_id=user_id,
            exclude_expired=True,
        )
        if variant is None:
            raise RouteVariantNotFoundError(f"Route variant {variant_uuid} not found or expired.")

        if not variant.features:
            raise ValueError(f"Route variant {variant_uuid} has no feature vector.")

        task_id = variant.task_id
        rating_id = await create_route_rating_from_variant(session=db, variant=variant)
        await delete_route_variants_by_task_id(session=db, task_id=task_id)
        await db.commit()
        return str(rating_id)

    @staticmethod
    async def rate(
        rating_id: uuid.UUID,
        rating_value: int,
        db: AsyncSession,
    ) -> None:
        rating_obj = await get_route_rating_by_id(session=db, rating_id=rating_id)
        if rating_obj is None:
            raise RouteVariantNotFoundError(f"Route rating {rating_id} not found.")

        next_seq_num: int | None = None
        if rating_obj.seq_num is None:
            next_seq_num = await get_latest_seq_num_for_user(session=db, user_id=rating_obj.user_id) + 1

        await update_route_rating_by_id(
            session=db,
            rating_id=rating_id,
            rating=rating_value,
            seq_num=next_seq_num,
        )

        await db.commit()
