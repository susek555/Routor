import logging
from pathlib import Path

from celery import uuid
from fastapi import APIRouter, Body, Depends, status

from src.api.data.route_generation_response import RouteGenerationResponse
from src.api.data.routes_get_response import RouteVariantResponse, TaskRouteVariantsResponse
from src.api.data.task_payload import TaskPayload
from src.api.services.auth_service import AuthService, CurrentUser
from src.api.services.routes_service import RouteService
from src.database.database import DbSession
from src.database.query.route import get_route_variants_by_task_id

logger = logging.getLogger(__name__)
routes_router = APIRouter(
    prefix="/routes",
    tags=["Routes"],
    dependencies=[Depends(AuthService.get_current_user)],  # Ensure the user is authenticated
)


@routes_router.post(
    "/generate",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RouteGenerationResponse,
)
async def generate_route(payload: TaskPayload, current_user: CurrentUser) -> RouteGenerationResponse:
    task_id = RouteService.dispatch(payload, user_id=current_user.id)
    return RouteGenerationResponse(task_id=task_id)


@routes_router.get(
    "/{task_id}",
    response_model=TaskRouteVariantsResponse,
    status_code=status.HTTP_200_OK,
)
async def get_task_routes(
    task_id: str,
    db: DbSession,
):
    """Retrieves all generated route variants for a given task for an authenticated user."""
    variants = await get_route_variants_by_task_id(db, task_id)

    return TaskRouteVariantsResponse(
        task_id=task_id,
        total_variants=len(variants),
        variants=[RouteVariantResponse.model_validate(v) for v in variants],
    )


@routes_router.post(
    "/pick/{variant_id}",
    response_model=str,
    status_code=status.HTTP_200_OK,
)
async def pick_route_variant(variant_id: str, db: DbSession) -> str:
    """Allows the user to select a preferred route variant, returning a unique rating identifier."""
    return RouteService.pick(variant_id)


@routes_router.put(
    "/rate/{rating_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def rate_route(
    db: DbSession,
    rating_id: uuid.UUID = Path(...),
    rating: int = Body(..., ge=1, le=5, embed=True),
) -> None:
    """Creates initial sequence number and rating, or updates an existing rating."""
    await RouteService.rate(
        rating_id=rating_id,
        rating_value=rating,
        db=db,
    )
