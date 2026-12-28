import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.api.auth as auth_router_module
from fastapi import FastAPI, status
from httpx import ASGITransport, AsyncClient
from src.api.auth import auth_router
from src.api.exceptions.exceptions import (
    InvalidCredentialsError,
    InvalidTokenError,
    RouteVariantNotFoundError,
    ServiceUnavailableError,
    UsernameAlreadyExistsError,
)
from src.api.exceptions.exceptions_handler import setup_exception_handlers
from src.database.database import get_db

AUTH_MODULE_PATH = auth_router_module.__name__
AUTH_SERVICE_PATH = "src.api.services.auth_service.AuthService"


@pytest.fixture
def app():
    """FastAPI test application containing auth router with registered exception handlers."""
    test_app = FastAPI()
    setup_exception_handlers(test_app)
    test_app.include_router(auth_router)
    return test_app


@pytest.fixture
def mock_db_session():
    return AsyncMock()


@pytest.fixture
def valid_credentials_payload():
    return {
        "username": "runner_one",
        "password": "secret-password-123",
    }


class TestAuthRegisterEndpoint:
    @patch(f"{AUTH_MODULE_PATH}.AuthService.register_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_register_success_returns_201(
        self,
        mock_register_user,
        app,
        mock_db_session,
        valid_credentials_payload,
    ):
        """Verifies that POST /auth/register creates a user and returns a token with 201 status."""
        expires_at = datetime.now(UTC) + timedelta(days=365)
        mock_register_user.return_value = ("raw-register-token", expires_at)
        app.dependency_overrides[get_db] = lambda: mock_db_session

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/register", json=valid_credentials_payload)

            assert response.status_code == status.HTTP_201_CREATED
            data = response.json()
            assert data["token"] == "raw-register-token"
            assert "expires_at" in data

            mock_register_user.assert_awaited_once_with(
                session=mock_db_session,
                username=valid_credentials_payload["username"],
                password=valid_credentials_payload["password"],
            )
        finally:
            app.dependency_overrides.clear()

    @patch(f"{AUTH_MODULE_PATH}.AuthService.register_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_register_conflict_returns_409(
        self,
        mock_register_user,
        app,
        mock_db_session,
        valid_credentials_payload,
    ):
        """Verifies that registering an existing username returns 409 Conflict."""
        mock_register_user.side_effect = UsernameAlreadyExistsError("Username is already taken")
        app.dependency_overrides[get_db] = lambda: mock_db_session

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/register", json=valid_credentials_payload)

            assert response.status_code == status.HTTP_409_CONFLICT
            assert "already taken" in response.json()["detail"].lower()
        finally:
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_register_invalid_payload_returns_422(self, app):
        """Verifies that missing fields return 422 Unprocessable Entity."""
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/auth/register", json={"username": "only_username"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


class TestAuthLoginEndpoint:
    @patch(f"{AUTH_MODULE_PATH}.AuthService.login_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_login_success_returns_200(
        self,
        mock_login_user,
        app,
        mock_db_session,
        valid_credentials_payload,
    ):
        """Verifies that POST /auth/login authenticates valid credentials and returns 200."""
        expires_at = datetime.now(UTC) + timedelta(hours=24)
        mock_login_user.return_value = ("raw-login-token", expires_at)
        app.dependency_overrides[get_db] = lambda: mock_db_session

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/login", json=valid_credentials_payload)

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["token"] == "raw-login-token"
            assert "expires_at" in data

            mock_login_user.assert_awaited_once_with(
                session=mock_db_session,
                username=valid_credentials_payload["username"],
                password=valid_credentials_payload["password"],
            )
        finally:
            app.dependency_overrides.clear()

    @patch(f"{AUTH_MODULE_PATH}.AuthService.login_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_login_invalid_credentials_returns_401(
        self,
        mock_login_user,
        app,
        mock_db_session,
        valid_credentials_payload,
    ):
        """Verifies that invalid credentials return 401 Unauthorized."""
        mock_login_user.side_effect = InvalidCredentialsError("Invalid username or password")
        app.dependency_overrides[get_db] = lambda: mock_db_session

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/login", json=valid_credentials_payload)

            assert response.status_code == status.HTTP_401_UNAUTHORIZED
        finally:
            app.dependency_overrides.clear()


class TestAuthLogoutEndpoint:
    @patch(f"{AUTH_MODULE_PATH}.AuthService.logout_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_logout_success_returns_204(
        self,
        mock_logout_user,
        app,
        mock_db_session,
    ):
        """Verifies that POST /auth/logout revokes the token and returns 204 No Content."""
        app.dependency_overrides[get_db] = lambda: mock_db_session
        raw_token = "raw-token-to-revoke"

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/logout", json={"token": raw_token})

            assert response.status_code == status.HTTP_204_NO_CONTENT
            mock_logout_user.assert_awaited_once_with(
                session=mock_db_session,
                raw_token=raw_token,
            )
        finally:
            app.dependency_overrides.clear()

    @patch(f"{AUTH_MODULE_PATH}.AuthService.logout_user", new_callable=AsyncMock)
    @pytest.mark.asyncio
    async def test_logout_invalid_token_returns_error_status(
        self,
        mock_logout_user,
        app,
        mock_db_session,
    ):
        """Verifies that revoking an invalid token is mapped by setup_exception_handlers."""
        mock_logout_user.side_effect = InvalidTokenError("Token is invalid or expired")
        app.dependency_overrides[get_db] = lambda: mock_db_session

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/auth/logout", json={"token": "expired-token"})

            assert response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_401_UNAUTHORIZED)
        finally:
            app.dependency_overrides.clear()
