import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import PreferencesModel
from src.database.query.preferences_models import (
    get_preferences_model_by_user_id,
    upsert_preferences_model,
)


@pytest.fixture
def mock_session():
    """Creates a mocked SQLAlchemy AsyncSession for preferences query unit tests."""
    session = MagicMock(spec=AsyncSession)
    session.execute = AsyncMock()
    return session


def _make_scalar_one_or_none_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _make_scalar_one_result(value):
    result = MagicMock()
    result.scalar_one.return_value = value
    return result


class TestGetPreferencesModelByUserId:
    @pytest.mark.asyncio
    async def test_returns_preferences_model_when_found(self, mock_session):
        """Returns the persisted PreferencesModel matching user_id."""
        user_id = uuid.uuid4()
        expected_model = MagicMock(spec=PreferencesModel, user_id=user_id)
        mock_session.execute.return_value = _make_scalar_one_or_none_result(expected_model)

        result = await get_preferences_model_by_user_id(mock_session, user_id)

        assert result is expected_model
        mock_session.execute.assert_awaited_once()
        compiled_sql = str(mock_session.execute.call_args[0][0].compile())
        assert "preferences_model" in compiled_sql
        assert "user_id" in compiled_sql

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self, mock_session):
        """Returns None when no PreferencesModel exists for user_id."""
        user_id = uuid.uuid4()
        mock_session.execute.return_value = _make_scalar_one_or_none_result(None)

        result = await get_preferences_model_by_user_id(mock_session, user_id)

        assert result is None
        mock_session.execute.assert_awaited_once()


class TestUpsertPreferencesModel:
    @pytest.mark.asyncio
    async def test_upserts_preferences_model_and_returns_record(self, mock_session):
        """Executes PostgreSQL ON CONFLICT DO UPDATE with RETURNING and returns the model."""
        user_id = uuid.uuid4()
        weights_blob = b"serialized-weights-v1"
        last_processed_seq = 42

        expected_model = MagicMock(
            spec=PreferencesModel,
            user_id=user_id,
            weights_blob=weights_blob,
            last_processed_seq=last_processed_seq,
        )
        mock_session.execute.return_value = _make_scalar_one_result(expected_model)

        result = await upsert_preferences_model(
            session=mock_session,
            user_id=user_id,
            weights_blob=weights_blob,
            last_processed_seq=last_processed_seq,
        )

        assert result is expected_model
        mock_session.execute.assert_awaited_once()

        statement = mock_session.execute.call_args[0][0]
        from sqlalchemy.dialects import postgresql

        compiled_sql = str(statement.compile(dialect=postgresql.dialect())).upper()
        assert "INSERT INTO" in compiled_sql
        assert "ON CONFLICT (USER_ID) DO UPDATE SET" in compiled_sql
        assert "EXCLUDED.WEIGHTS_BLOB" in compiled_sql
        assert "EXCLUDED.LAST_PROCESSED_SEQ" in compiled_sql
        assert "UPDATED_AT" in compiled_sql
        assert "RETURNING" in compiled_sql

    @pytest.mark.asyncio
    async def test_propagates_scalar_one_error_on_empty_returning(self, mock_session):
        """Propagates SQLAlchemy error if RETURNING yields no row."""
        user_id = uuid.uuid4()
        result_mock = MagicMock()
        result_mock.scalar_one.side_effect = RuntimeError("No row returned")
        mock_session.execute.return_value = result_mock

        with pytest.raises(RuntimeError, match="No row returned"):
            await upsert_preferences_model(
                session=mock_session,
                user_id=user_id,
                weights_blob=b"blob",
                last_processed_seq=1,
            )

        mock_session.execute.assert_awaited_once()
