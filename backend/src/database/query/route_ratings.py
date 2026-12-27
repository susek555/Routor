import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import RouteRating, RouteVariant


async def create_route_rating_from_variant(
    session: AsyncSession,
    variant: RouteVariant,
) -> uuid.UUID:
    """Creates a rating record from a RouteVariant (seq_num=NULL, rating=NULL)."""
    entity = RouteRating(
        user_id=variant.user_id,
        seq_num=None,
        rating=None,
        features=variant.features,
    )
    session.add(entity)
    await session.flush()
    return entity.id


async def get_latest_seq_num_for_user(
    session: AsyncSession,
    user_id: uuid.UUID,
) -> int:
    """Returns the highest seq_num assigned to the user (0 if none exist)."""
    stmt = select(func.coalesce(func.max(RouteRating.seq_num), 0)).where(
        RouteRating.user_id == user_id,
    )
    result = await session.execute(stmt)
    return int(result.scalar_one())


async def get_route_rating_by_id(
    session: AsyncSession,
    rating_id: uuid.UUID,
) -> RouteRating | None:
    """Fetches a RouteRating record by UUID."""
    stmt = select(RouteRating).where(RouteRating.id == rating_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def update_route_rating_by_id(
    session: AsyncSession,
    rating_id: uuid.UUID,
    rating: int,
    seq_num: int | None = None,
) -> RouteRating | None:
    """Updates rating and optionally sets seq_num when provided."""
    values: dict[str, int] = {"rating": rating}
    if seq_num is not None:
        values["seq_num"] = seq_num

    stmt = (
        update(RouteRating)
        .where(RouteRating.id == rating_id)
        .values(**values)
        .returning(RouteRating)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_route_ratings_by_user_and_seq_range(
    session: AsyncSession,
    user_id: uuid.UUID,
    min_seq_num: int | None = None,
    max_seq_num: int | None = None,
) -> list[RouteRating]:
    """Fetches rated RouteRating records for a user within an optional inclusive seq_num range."""
    stmt = select(RouteRating).where(
        RouteRating.user_id == user_id,
        RouteRating.seq_num.is_not(None),
    )

    if min_seq_num is not None:
        stmt = stmt.where(RouteRating.seq_num >= min_seq_num)
    if max_seq_num is not None:
        stmt = stmt.where(RouteRating.seq_num <= max_seq_num)

    stmt = stmt.order_by(RouteRating.seq_num.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())
