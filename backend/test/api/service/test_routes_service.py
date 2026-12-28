import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.api.services.routes_service as route_service_module
from kombu.exceptions import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from src.api.data.task_payload import TaskPayload
from src.api.exceptions.exceptions import RouteVariantNotFoundError, ServiceUnavailableError
from src.api.services.routes_service import RouteService

MODULE_PATH = route_service_module.__name__


@pytest.fixture
def sample_payload():
    """Returns a valid TaskPayload instance for dispatch tests."""
    return TaskPayload(
        center={"latitude": 52.2297, "longitude": 21.0122},
        target_distance=10000.0,
        fcm_token="sample_fcm_token_123",
    )


@pytest.fixture
def mock_async_db():
    """Provides a mocked SQLAlchemy AsyncSession."""
    db = MagicMock(spec=AsyncSession)
    db.commit = AsyncMock()
    return db


class TestRouteServiceDispatch:
    @patch(f"{MODULE_PATH}.generate_route_task.delay")
    def test_dispatch_schedules_task_with_user_id(self, mock_delay, sample_payload):
        """Serializes payload with user_id, enqueues Celery task, and returns its ID."""
        user_id = uuid.UUID("b1a7d6e4-9876-4f32-bb99-31741f2389a1")
        mock_delay.return_value = SimpleNamespace(id="celery-task-id-1")

        task_id = RouteService.dispatch(sample_payload, user_id)

        assert task_id == "celery-task-id-1"
        mock_delay.assert_called_once()
        sent_payload = mock_delay.call_args[0][0]
        assert sent_payload["user_id"] == str(user_id)
        assert sent_payload["target_distance"] == pytest.approx(10000.0)
        assert sent_payload["center"] == {"latitude": 52.2297, "longitude": 21.0122}

    @patch(f"{MODULE_PATH}.generate_route_task.delay")
    def test_dispatch_raises_service_unavailable_on_broker_error(self, mock_delay, sample_payload):
        """Translates Kombu OperationalError into ServiceUnavailableError."""
        mock_delay.side_effect = OperationalError("Broker down")

        with pytest.raises(ServiceUnavailableError) as exc_info:
            RouteService.dispatch(sample_payload, "user-123")

        assert "Message broker is unreachable." in str(exc_info.value)


class TestRouteServicePick:
    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.delete_route_variants_by_task_id", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.create_route_rating_from_variant", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_route_variant_by_id", new_callable=AsyncMock)
    async def test_pick_creates_rating_deletes_variants_and_commits(
        self,
        mock_get_variant,
        mock_create_rating,
        mock_delete_variants,
        mock_async_db,
    ):
        """Creates a pending RouteRating, cleans up task variants, commits, and returns rating ID."""
        variant_id = uuid.uuid4()
        task_id = uuid.uuid4()
        rating_id = uuid.uuid4()
        variant = SimpleNamespace(id=variant_id, task_id=task_id, features={"length": 10000.0})

        mock_get_variant.return_value = variant
        mock_create_rating.return_value = rating_id

        result = await RouteService.pick(str(variant_id), mock_async_db)

        assert result == str(rating_id)
        mock_get_variant.assert_awaited_once_with(session=mock_async_db, variant_id=variant_id)
        mock_create_rating.assert_awaited_once_with(session=mock_async_db, variant=variant)
        mock_delete_variants.assert_awaited_once_with(session=mock_async_db, task_id=task_id)
        mock_async_db.commit.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.get_route_variant_by_id", new_callable=AsyncMock)
    async def test_pick_raises_not_found_when_variant_missing(self, mock_get_variant, mock_async_db):
        """Raises RouteVariantNotFoundError and does not commit if variant does not exist."""
        variant_id = uuid.uuid4()
        mock_get_variant.return_value = None

        with pytest.raises(RouteVariantNotFoundError):
            await RouteService.pick(variant_id, mock_async_db)

        mock_async_db.commit.assert_not_awaited()

    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.create_route_rating_from_variant", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_route_variant_by_id", new_callable=AsyncMock)
    async def test_pick_raises_value_error_when_features_missing(
        self,
        mock_get_variant,
        mock_create_rating,
        mock_async_db,
    ):
        """Raises ValueError if variant has an empty or missing feature vector."""
        variant_id = uuid.uuid4()
        mock_get_variant.return_value = SimpleNamespace(id=variant_id, task_id=uuid.uuid4(), features={})

        with pytest.raises(ValueError, match="no feature vector"):
            await RouteService.pick(variant_id, mock_async_db)

        mock_create_rating.assert_not_awaited()
        mock_async_db.commit.assert_not_awaited()


class TestRouteServiceRate:
    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.update_route_rating_by_id", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_latest_seq_num_for_user", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_route_rating_by_id", new_callable=AsyncMock)
    async def test_rate_assigns_next_seq_num_when_none(
        self,
        mock_get_rating,
        mock_get_latest_seq,
        mock_update_rating,
        mock_async_db,
    ):
        """Computes seq_num = latest + 1 when rating_obj.seq_num is None."""
        rating_id = uuid.uuid4()
        user_id = uuid.uuid4()
        mock_get_rating.return_value = SimpleNamespace(id=rating_id, user_id=user_id, seq_num=None)
        mock_get_latest_seq.return_value = 4

        await RouteService.rate(rating_id=rating_id, rating_value=5, db=mock_async_db)

        mock_get_latest_seq.assert_awaited_once_with(session=mock_async_db, user_id=user_id)
        mock_update_rating.assert_awaited_once_with(
            session=mock_async_db,
            rating_id=rating_id,
            rating=5,
            seq_num=5,
        )
        mock_async_db.commit.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.update_route_rating_by_id", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_latest_seq_num_for_user", new_callable=AsyncMock)
    @patch(f"{MODULE_PATH}.get_route_rating_by_id", new_callable=AsyncMock)
    async def test_rate_preserves_existing_seq_num(
        self,
        mock_get_rating,
        mock_get_latest_seq,
        mock_update_rating,
        mock_async_db,
    ):
        """Keeps seq_num=None in update call when rating already has a sequence number."""
        rating_id = uuid.uuid4()
        user_id = uuid.uuid4()
        mock_get_rating.return_value = SimpleNamespace(id=rating_id, user_id=user_id, seq_num=2)

        await RouteService.rate(rating_id=rating_id, rating_value=3, db=mock_async_db)

        mock_get_latest_seq.assert_not_awaited()
        mock_update_rating.assert_awaited_once_with(
            session=mock_async_db,
            rating_id=rating_id,
            rating=3,
            seq_num=None,
        )
        mock_async_db.commit.assert_awaited_once()

    @pytest.mark.asyncio
    @patch(f"{MODULE_PATH}.get_route_rating_by_id", new_callable=AsyncMock)
    async def test_rate_raises_not_found_when_rating_missing(self, mock_get_rating, mock_async_db):
        """Raises RouteVariantNotFoundError when rating record does not exist."""
        rating_id = uuid.uuid4()
        mock_get_rating.return_value = None

        with pytest.raises(RouteVariantNotFoundError):
            await RouteService.rate(rating_id=rating_id, rating_value=4, db=mock_async_db)

        mock_async_db.commit.assert_not_awaited()
