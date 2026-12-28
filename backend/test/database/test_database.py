import importlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.database.database as db_module
from src.database.database import get_db, get_sync_db

DB_MODULE_PATH = db_module.__name__


class TestDatabaseUrls:
    def test_url_driver_conversions_are_consistent(self, monkeypatch):
        """Verifies asyncpg and psycopg2 URL conversions when reloading the module."""
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql://runner:secret@localhost:5432/routor_db",
        )
        reloaded = importlib.reload(db_module)

        try:
            assert reloaded.ASYNC_DATABASE_URL == "postgresql+asyncpg://runner:secret@localhost:5432/routor_db"
            assert reloaded.SYNC_DATABASE_URL == "postgresql://runner:secret@localhost:5432/routor_db"
        finally:
            monkeypatch.delenv("DATABASE_URL", raising=False)
            importlib.reload(db_module)


class TestGetDb:
    @pytest.mark.asyncio
    async def test_yields_session_and_commits_on_success(self):
        """Yields an AsyncSession and commits the transaction when no exception occurs."""
        mock_session = AsyncMock()
        session_ctx = MagicMock()
        session_ctx.__aenter__.return_value = mock_session
        session_ctx.__aexit__.return_value = None

        with patch(f"{DB_MODULE_PATH}.AsyncSessionLocal", return_value=session_ctx):
            gen = get_db()
            yielded = await anext(gen)

            assert yielded is mock_session

            with pytest.raises(StopAsyncIteration):
                await anext(gen)

            mock_session.commit.assert_awaited_once()
            mock_session.rollback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_rolls_back_and_reraises_on_exception(self):
        """Rolls back the transaction and re-raises when downstream code fails."""
        mock_session = AsyncMock()
        session_ctx = MagicMock()
        session_ctx.__aenter__.return_value = mock_session
        session_ctx.__aexit__.return_value = None

        with patch(f"{DB_MODULE_PATH}.AsyncSessionLocal", return_value=session_ctx):
            gen = get_db()
            await anext(gen)

            with pytest.raises(RuntimeError, match="boom"):
                await gen.athrow(RuntimeError("boom"))

            mock_session.rollback.assert_awaited_once()
            mock_session.commit.assert_not_awaited()


class TestGetSyncDb:
    def test_yields_session_commits_and_closes_on_success(self):
        """Yields a sync Session, commits, and closes it on normal exit."""
        mock_session = MagicMock()

        with patch(f"{DB_MODULE_PATH}.SyncSessionLocal", return_value=mock_session):
            with get_sync_db() as session:
                assert session is mock_session

            mock_session.commit.assert_called_once()
            mock_session.rollback.assert_not_called()
            mock_session.close.assert_called_once()

    def test_rolls_back_closes_and_reraises_on_exception(self):
        """Rolls back, closes the session, and re-raises when an exception occurs."""
        mock_session = MagicMock()

        with patch(f"{DB_MODULE_PATH}.SyncSessionLocal", return_value=mock_session):
            with pytest.raises(ValueError, match="invalid state"):
                with get_sync_db():
                    raise ValueError("invalid state")

            mock_session.rollback.assert_called_once()
            mock_session.commit.assert_not_called()
            mock_session.close.assert_called_once()
