import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import RefreshToken, User
from src.database.query.auth import (
    create_refresh_token,
    create_user_with_token,
    get_active_user_by_id,
    get_active_user_by_username,
    get_user_by_username,
    get_valid_refresh_token,
    revoke_refresh_token,
)


@pytest.fixture
def mock_session():
    """Creates a mocked SQLAlchemy AsyncSession for query unit tests."""
    session = MagicMock(spec=AsyncSession)
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.add = MagicMock()
    return session


def _make_execute_result(scalar_value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = scalar_value
    return result


class TestGetUserByUsername:
    @pytest.mark.asyncio
    async def test_returns_user_when_found(self, mock_session):
        """Returns the User entity matching the requested username."""
        expected_user = MagicMock(spec=User, username="runner_one")
        mock_session.execute.return_value = _make_execute_result(expected_user)

        result = await get_user_by_username(mock_session, "runner_one")

        assert result is expected_user
        mock_session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self, mock_session):
        """Returns None when no user matches the username."""
        mock_session.execute.return_value = _make_execute_result(None)

        result = await get_user_by_username(mock_session, "missing_user")

        assert result is None
        mock_session.execute.assert_awaited_once()


class TestGetActiveUserByUsername:
    @pytest.mark.asyncio
    async def test_returns_active_user(self, mock_session):
        """Returns a non-deleted User matching the username."""
        expected_user = MagicMock(spec=User, username="runner_one", is_deleted=False)
        mock_session.execute.return_value = _make_execute_result(expected_user)

        result = await get_active_user_by_username(mock_session, "runner_one")

        assert result is expected_user
        mock_session.execute.assert_awaited_once()


class TestGetActiveUserById:
    @pytest.mark.asyncio
    async def test_returns_active_user_by_id(self, mock_session):
        """Returns a non-deleted User matching the given ID."""
        user_id = uuid.uuid4()
        expected_user = MagicMock(spec=User, id=user_id, is_deleted=False)
        mock_session.execute.return_value = _make_execute_result(expected_user)

        result = await get_active_user_by_id(mock_session, user_id)

        assert result is expected_user
        mock_session.execute.assert_awaited_once()


class TestCreateUserWithToken:
    @pytest.mark.asyncio
    async def test_creates_user_flushes_adds_token_and_commits(self, mock_session):
        """Adds User, flushes for ID, creates RefreshToken, and commits the transaction."""
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=30)

        def _fake_flush():
            added_user = mock_session.add.call_args_list[0][0][0]
            added_user.id = uuid.uuid4()

        mock_session.flush.side_effect = _fake_flush

        user = await create_user_with_token(
            session=mock_session,
            username="runner_new",
            password_hash="hashed_pw",
            token_hash="hashed_token",
            expires_at=expires_at,
            now=now,
        )

        assert isinstance(user, User)
        assert user.username == "runner_new"
        assert user.password_hash == "hashed_pw"
        assert user.last_login_at == now

        assert mock_session.add.call_count == 2
        added_token = mock_session.add.call_args_list[1][0][0]
        assert isinstance(added_token, RefreshToken)
        assert added_token.user_id == user.id
        assert added_token.token_hash == "hashed_token"
        assert added_token.expires_at == expires_at

        mock_session.flush.assert_awaited_once()
        mock_session.commit.assert_awaited_once()


class TestCreateRefreshToken:
    @pytest.mark.asyncio
    async def test_updates_last_login_adds_token_and_commits(self, mock_session):
        """Updates user.last_login_at, adds a new RefreshToken, and commits."""
        user_id = uuid.uuid4()
        user = User(id=user_id, username="runner_one", password_hash="hashed_pw")
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=7)

        await create_refresh_token(
            session=mock_session,
            user=user,
            token_hash="new_token_hash",
            expires_at=expires_at,
            now=now,
        )

        assert user.last_login_at == now
        mock_session.add.assert_called_once()
        added_token = mock_session.add.call_args[0][0]
        assert isinstance(added_token, RefreshToken)
        assert added_token.user_id == user_id
        assert added_token.token_hash == "new_token_hash"
        assert added_token.expires_at == expires_at
        mock_session.commit.assert_awaited_once()


class TestRevokeRefreshToken:
    @pytest.mark.asyncio
    async def test_revokes_active_token_and_commits(self, mock_session):
        """Sets revoked_at on an active token row and commits."""
        revoked_at = datetime.now(UTC)
        token_row = RefreshToken(
            user_id=uuid.uuid4(),
            token_hash="active_hash",
            expires_at=revoked_at + timedelta(days=1),
            revoked_at=None,
        )
        mock_session.execute.return_value = _make_execute_result(token_row)

        await revoke_refresh_token(mock_session, "active_hash", revoked_at)

        assert token_row.revoked_at == revoked_at
        mock_session.commit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_does_not_commit_when_token_not_found(self, mock_session):
        """Skips commit when no active refresh token matches token_hash."""
        mock_session.execute.return_value = _make_execute_result(None)

        await revoke_refresh_token(mock_session, "missing_hash", datetime.now(UTC))

        mock_session.commit.assert_not_awaited()


class TestGetValidRefreshToken:
    @pytest.mark.asyncio
    async def test_returns_valid_token(self, mock_session):
        """Returns the RefreshToken when found and valid."""
        now = datetime.now(UTC)
        expected_token = RefreshToken(
            user_id=uuid.uuid4(),
            token_hash="valid_hash",
            expires_at=now + timedelta(hours=1),
            revoked_at=None,
        )
        mock_session.execute.return_value = _make_execute_result(expected_token)

        result = await get_valid_refresh_token(mock_session, "valid_hash", now)

        assert result is expected_token
        mock_session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_none_when_no_valid_token(self, mock_session):
        """Returns None when token is missing, expired, or revoked."""
        mock_session.execute.return_value = _make_execute_result(None)

        result = await get_valid_refresh_token(mock_session, "expired_hash", datetime.now(UTC))

        assert result is None
