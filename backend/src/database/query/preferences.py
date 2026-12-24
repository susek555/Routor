import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import PreferencesModel


async def get_preferences_model_by_user_id(
    session: AsyncSession,
    user_id: uuid.UUID,
) -> PreferencesModel | None:
    """Fetches the persisted preferences model record for a user."""
    stmt = select(PreferencesModel).where(PreferencesModel.user_id == user_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def upsert_preferences_model(
    session: AsyncSession,
    user_id: uuid.UUID,
    weights_blob: bytes,
    last_processed_seq: int,
) -> PreferencesModel:
    """Inserts or overwrites the user's preferences model record."""
    stmt = (
        insert(PreferencesModel)
        .values(
            user_id=user_id,
            weights_blob=weights_blob,
            last_processed_seq=last_processed_seq,
        )
        .on_conflict_do_update(
            index_elements=[PreferencesModel.user_id],
            set_={
                "weights_blob": insert(PreferencesModel).excluded.weights_blob,
                "last_processed_seq": insert(PreferencesModel).excluded.last_processed_seq,
                "updated_at": func.current_timestamp(),
            },
        )
        .returning(PreferencesModel)
    )
    result = await session.execute(stmt)
    return result.scalar_one()
