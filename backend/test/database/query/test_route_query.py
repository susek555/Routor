import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.database.query.route as route_query_module
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.dto.route import CalculatedVariantDTO
from src.database.models import RouteVariant
from src.database.query.route import (
    delete_route_variants_by_task_id,
    get_route_variant_by_id,
    get_route_variants_by_task_id,
    save_route_variants_sync,
)

ROUTE_QUERY_MODULE_PATH = route_query_module.__name__


@pytest.fixture
def mock_async_session():
    """Creates a mocked SQLAlchemy AsyncSession for route query unit tests."""
    session = MagicMock(spec=AsyncSession)
    session.execute = AsyncMock()
    return session


def _make_scalar_one_or_none_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _make_scalars_all_result(values):
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = values
    result = MagicMock()
    result.scalars.return_value = scalars_mock
    return result


class TestSaveRouteVariantsSync:
    @patch(f"{ROUTE_QUERY_MODULE_PATH}.get_sync_db")
    def test_saves_variants_flushes_ids_and_sets_ttl(self, mock_get_sync_db):
        """Adds RouteVariant entities, flushes to populate IDs, and returns them in order."""
        mock_sync_session = MagicMock()
        mock_get_sync_db.return_value.__enter__.return_value = mock_sync_session

        generated_ids = [uuid.uuid4(), uuid.uuid4()]

        def _fake_flush():
            added_entities = mock_sync_session.add_all.call_args[0][0]
            for entity, entity_id in zip(added_entities, generated_ids, strict=True):
                entity.id = entity_id

        mock_sync_session.flush.side_effect = _fake_flush

        user_id = uuid.uuid4()
        task_id = "task-save-variants-1"
        variants = [
            CalculatedVariantDTO(
                variant_index=0,
                distance_meters=5000.0,
                fitness_score=0.92,
                preferences_score=0.85,
                personal_model_used=True,
                features={"park_ratio": 0.6},
                geojson={"type": "LineString", "coordinates": [[21.0, 52.2], [21.01, 52.21]]},
            ),
            CalculatedVariantDTO(
                variant_index=1,
                distance_meters=5150.0,
                fitness_score=0.88,
                preferences_score=0.80,
                personal_model_used=False,
                features={"park_ratio": 0.4},
                geojson={"type": "LineString", "coordinates": [[21.0, 52.2], [21.02, 52.22]]},
            ),
        ]

        before_call = datetime.now(UTC)
        result_ids = save_route_variants_sync(
            task_id=task_id,
            user_id=user_id,
            variants=variants,
            ttl_hours=12,
        )
        after_call = datetime.now(UTC)

        assert result_ids == generated_ids
        mock_sync_session.add_all.assert_called_once()
        entities = mock_sync_session.add_all.call_args[0][0]
        assert len(entities) == 2
        assert all(isinstance(e, RouteVariant) for e in entities)
        assert entities[0].user_id == user_id
        assert entities[0].task_id == task_id
        assert entities[0].variant_index == 0
        assert entities[0].distance_meters == pytest.approx(5000.0)
        assert entities[0].fitness_score == pytest.approx(0.92)
        assert entities[0].preferences_score == pytest.approx(0.85)
        assert entities[0].personal_model_used is True
        assert entities[0].features == {"park_ratio": 0.6}
        assert entities[1].personal_model_used is False
        assert before_call <= entities[0].created_at <= after_call
        assert entities[0].expires_at == entities[0].created_at + timedelta(hours=12)
        mock_sync_session.flush.assert_called_once()

    @patch(f"{ROUTE_QUERY_MODULE_PATH}.get_sync_db")
    def test_saves_empty_variants_list(self, mock_get_sync_db):
        """Handles an empty variants list and returns an empty ID list."""
        mock_sync_session = MagicMock()
        mock_get_sync_db.return_value.__enter__.return_value = mock_sync_session

        result_ids = save_route_variants_sync(
            task_id="task-empty",
            user_id=uuid.uuid4(),
            variants=[],
        )

        assert result_ids == []
        mock_sync_session.add_all.assert_called_once_with([])
        mock_sync_session.flush.assert_called_once()


class TestGetRouteVariantsByTaskId:
    @pytest.mark.asyncio
    async def test_returns_variants_ordered_by_variant_index(self, mock_async_session):
        """Fetches RouteVariant rows for task_id ordered by variant_index ascending."""
        task_id = "task-123"
        v0 = MagicMock(spec=RouteVariant, variant_index=0)
        v1 = MagicMock(spec=RouteVariant, variant_index=1)
        mock_async_session.execute.return_value = _make_scalars_all_result([v0, v1])

        result = await get_route_variants_by_task_id(mock_async_session, task_id)

        assert result == [v0, v1]
        assert isinstance(result, list)
        mock_async_session.execute.assert_awaited_once()
        compiled_sql = str(mock_async_session.execute.call_args[0][0].compile()).upper()
        assert "ROUTE_VARIANTS.TASK_ID" in compiled_sql
        assert "ORDER BY ROUTE_VARIANTS.VARIANT_INDEX ASC" in compiled_sql

    @pytest.mark.asyncio
    async def test_returns_empty_list_when_no_variants_exist(self, mock_async_session):
        """Returns an empty list when no variants match task_id."""
        mock_async_session.execute.return_value = _make_scalars_all_result([])

        result = await get_route_variants_by_task_id(mock_async_session, "missing-task")

        assert result == []
        mock_async_session.execute.assert_awaited_once()


class TestGetRouteVariantById:
    @pytest.mark.asyncio
    async def test_returns_variant_when_found(self, mock_async_session):
        """Returns the RouteVariant matching variant_id."""
        variant_id = uuid.uuid4()
        expected = MagicMock(spec=RouteVariant, id=variant_id)
        mock_async_session.execute.return_value = _make_scalar_one_or_none_result(expected)

        result = await get_route_variant_by_id(mock_async_session, variant_id)

        assert result is expected
        mock_async_session.execute.assert_awaited_once()
        compiled_sql = str(mock_async_session.execute.call_args[0][0].compile()).upper()
        assert "ROUTE_VARIANTS.ID" in compiled_sql

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self, mock_async_session):
        """Returns None when no RouteVariant matches variant_id."""
        mock_async_session.execute.return_value = _make_scalar_one_or_none_result(None)

        result = await get_route_variant_by_id(mock_async_session, uuid.uuid4())

        assert result is None
        mock_async_session.execute.assert_awaited_once()


class TestDeleteRouteVariantsByTaskId:
    @pytest.mark.asyncio
    async def test_deletes_variants_and_returns_rowcount(self, mock_async_session):
        """Executes DELETE by task_id and returns the number of deleted rows."""
        result_mock = MagicMock()
        result_mock.rowcount = 3
        mock_async_session.execute.return_value = result_mock

        deleted_count = await delete_route_variants_by_task_id(mock_async_session, "task-to-delete")

        assert deleted_count == 3
        assert isinstance(deleted_count, int)
        mock_async_session.execute.assert_awaited_once()
        compiled_sql = str(mock_async_session.execute.call_args[0][0].compile()).upper()
        assert "DELETE FROM ROUTE_VARIANTS" in compiled_sql
        assert "TASK_ID" in compiled_sql

    @pytest.mark.asyncio
    async def test_returns_zero_when_rowcount_is_none(self, mock_async_session):
        """Coalesces None rowcount to 0."""
        result_mock = MagicMock()
        result_mock.rowcount = None
        mock_async_session.execute.return_value = result_mock

        deleted_count = await delete_route_variants_by_task_id(mock_async_session, "task-none")

        assert deleted_count == 0
