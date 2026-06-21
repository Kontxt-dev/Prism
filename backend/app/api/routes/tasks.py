from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_write_rate_limit,
    enforce_task_create_rate_limit,
    get_current_user,
    get_task_service,
)
from app.db.models.user import User
from app.schemas.task import TaskClarifyRequest, TaskCreateRequest, TaskResponse
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskCreateRequest,
    _rate_limit: None = Depends(enforce_task_create_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    return await task_service.create_task(current_user.id, body)


@router.post("/{task_id}/clarify", response_model=TaskResponse)
async def clarify_task(
    task_id: UUID,
    body: TaskClarifyRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    return await task_service.clarify_task(current_user.id, task_id, body)
