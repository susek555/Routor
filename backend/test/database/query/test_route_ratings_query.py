import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from src.database.models import RouteRating, RouteVariant
from src.database.query.route_ratings import (
    create_route_rating_from_variant,
    get_latest_seq_num_for_user,
    get_route_rating_by_id,
    get_route_ratings_by_user_and_seq_range,
    update_route_rating_by_id,
)


@pytest.fixture
def mock_session():
    """Creates a mocked SQLAlchemy AsyncSession for route rating query unit tests."""
    session = MagicMock(spec=AsyncSession)
    session.execute = AsyncMock()
    session.flush = AsyncMock()
    session.add = MagicMock()
    return session


def _make_scalar_one_result(value):
    result = MagicMock()
    result.scalar_one.return_value = value
    return result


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


class TestCreateRouteRatingFromVariant:
    @pytest.mark.asyncio
    async def test_creates_rating_with_null_seq_and_rating_and_flushes(self, mock_session):
        """Adds RouteRating from variant metadata, flushes, and returns generated ID."""
        user_id = uuid.uuid4()
        expected_rating_id = uuid.uuid4()
        features = {"distance_km": 10.0, "park_ratio": 0.45}

        variant = MagicMock(spec=RouteVariant)
        variant.user_id = user_id
        variant.features = features

        def _fake_flush():
            added_entity = mock_session.add.call_args[0][0]
            added_entity.id = expected_rating_id

        mock_session.flush.side_effect = _fake_flush

        result_id = await create_route_rating_from_variant(mock_session, variant)

        assert result_id == expected_rating_id
        mock_session.add.assert_called_once()
        added_entity = mock_session.add.call_args[0][0]
        assert isinstance(added_entity, RouteRating)
        assert added_entity.user_id == user_id
        assert added_entity.seq_num is None
        assert added_entity.rating is None
        assert added_entity.features == features
        mock_session.flush.assert_awaited_once()


class TestGetLatestSeqNumForUser:
    @pytest.mark.asyncio
    async def test_returns_highest_seq_num_as_int(self, mock_session):
        """Returns the coalesced max seq_num for the user as an integer."""
        user_id = uuid.uuid4()
        mock_session.execute.return_value = _make_scalar_one_result(7)

        result = await get_latest_seq_num_for_user(mock_session, user_id)

        assert result == 7
        assert isinstance(result, int)
        mock_session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_zero_when_user_has_no_ratings(self, mock_session):
        """Returns 0 when COALESCE yields no previous seq_num."""
        user_id = uuid.uuid4()
        mock_session.execute.return_value = _make_scalar_one_result(0)

        result = await get_latest_seq_num_for_user(mock_session, user_id)

        assert result == 0
        mock_session.execute.assert_awaited_once()


class TestGetRouteRatingById:
    @pytest.mark.asyncio
    async def test_returns_rating_when_found(self, mock_session):
        """Returns the RouteRating entity matching rating_id."""
        rating_id = uuid.uuid4()
        expected = MagicMock(spec=RouteRating, id=rating_id)
        mock_session.execute.return_value = _make_scalar_one_or_none_result(expected)

        result = await get_route_rating_by_id(mock_session, rating_id)

        assert result is expected
        mock_session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self, mock_session):
        """Returns None when no RouteRating matches rating_id."""
        mock_session.execute.return_value = _make_scalar_one_or_none_result(None)

        result = await get_route_rating_by_id(mock_session, uuid.uuid4())

        assert result is None
        mock_session.execute.assert_awaited_once()


class TestUpdateRouteRatingById:
    @pytest.mark.asyncio
    async def test_updates_rating_and_seq_num_when_provided(self, mock_session):
        """Updates both rating and seq_num in SQL UPDATE RETURNING."""
        rating_id = uuid.uuid4()
        expected = MagicMock(spec=RouteRating, id=rating_id, rating=5, seq_num=3)
        mock_session.execute.return_value = _make_scalar_one_or_none_result(expected)

        result = await update_route_rating_by_id(
            session=mock_session,
            rating_id=rating_id,
            rating=5,
            seq_num=3,
        )

        assert result is expected
        mock_session.execute.assert_awaited_once()
        compiled_sql = str(mock_session.execute.call_args[0][0].compile()).upper()
        assert "UPDATE ROUTE_RATING" in compiled_sql
        assert "RATING" in compiled_sql
        assert "SEQ_NUM" in compiled_sql
        assert "RETURNING" in compiled_sql

    @pytest.mark.asyncio
    async def test_updates_only_rating_when_seq_num_is_none(self, mock_session):
        """Omits seq_num from SET clause when seq_num is None."""
        rating_id = uuid.uuid4()
        expected = MagicMock(spec=RouteRating, id=rating_id, rating=4)
        mock_session.execute.return_value = _make_scalar_one_or_none_result(expected)

        result = await update_route_rating_by_id(
            session=mock_session,
            rating_id=rating_id,
            rating=4,
            seq_num=None,
        )

        assert result is expected
        statement = mock_session.execute.call_args[0][0]
        compiled_sql = str(statement.compile()).upper()
        assert "UPDATE ROUTE_RATING" in compiled_sql
        assert "RETURNING" in compiled_sql
        assert "SEQ_NUM" not in statement.compile().params

    @pytest.mark.asyncio
    async def test_returns_none_when_record_missing(self, mock_session):
        """Returns None when UPDATE affects no rows."""
        mock_session.execute.return_value = _make_scalar_one_or_none_result(None)

        result = await update_route_rating_by_id(
            session=mock_session,
            rating_id=uuid.uuid4(),
            rating=2,
        )

        assert result is None


class TestGetRouteRatingsByUserAndSeqRange:
    @pytest.mark.asyncio
    async def test_returns_ratings_list_without_bounds(self, mock_session):
        """Fetches rated records for a user when min and max seq_num are omitted."""
        user_id = uuid.uuid4()
        r1 = MagicMock(spec=RouteRating, seq_num=1)
        r2 = MagicMock(spec=RouteRating, seq_num=2)
        mock_session.execute.return_value = _make_scalars_all_result([r1, r2])

        result = await get_route_ratings_by_user_and_seq_range(mock_session, user_id)

        assert result == [r1, r2]
        assert isinstance(result, list)
        mock_session.execute.assert_awaited_once()
        compiled_sql = str(mock_session.execute.call_args[0][0].compile()).upper()
        assert "SEQ_NUM IS NOT NULL" in compiled_sql
        assert "ORDER BY ROUTE_RATINGS.SEQ_NUM ASC" in compiled_sql

    @pytest.mark.asyncio
    async def test_applies_inclusive_min_and_max_seq_bounds(self, mock_session):
        """Includes both lower and upper inclusive seq_num predicates in compiled SQL."""
        user_id = uuid.uuid4()
        r3 = MagicMock(spec=RouteRating, seq_num=3)
        mock_session.execute.return_value = _make_scalars_all_result([r3])

        result = await get_route_ratings_by_user_and_seq_range(
            session=mock_session,
            user_id=user_id,
            min_seq_num=2,
            max_seq_num=5,
        )

        assert result == [r3]
        compiled_sql = str(mock_session.execute.call_args[0][0].compile()).upper()
        assert "ROUTE_RATINGS.SEQ_NUM >=" in compiled_sql
        assert "ROUTE_RATINGS.SEQ_NUM <=" in compiled_sql
