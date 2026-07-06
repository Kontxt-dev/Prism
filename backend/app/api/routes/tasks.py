from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    enforce_task_create_rate_limit,
    get_current_user,
    get_prompt_run_service,
    get_task_service,
)
from app.db.models.user import User
from app.schemas.prompt_run import PromptRunCreateRequest, PromptRunResponse
from app.schemas.task import TaskClarifyRequest, TaskCreateRequest, TaskDetailResponse, TaskResponse
from app.services.prompt_run_service import PromptRunService
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskResponse])
async def list_tasks(
    limit: int = 20,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> list[TaskResponse]:
    return await task_service.list_tasks(current_user.id, limit=min(limit, 100))


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskCreateRequest,
    _rate_limit: None = Depends(enforce_task_create_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    return await task_service.create_task(current_user.id, body)


@router.get("/{task_id}", response_model=TaskDetailResponse)
async def get_task(
    task_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> TaskDetailResponse:
    return await task_service.get_task(current_user.id, task_id)


@router.get("/{task_id}/runs", response_model=list[PromptRunResponse])
async def list_prompt_runs_for_task(
    task_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    prompt_run_service: PromptRunService = Depends(get_prompt_run_service),
) -> list[PromptRunResponse]:
    return await prompt_run_service.list_runs_for_task(current_user.id, task_id)


@router.post("/{task_id}/runs", response_model=PromptRunResponse, status_code=status.HTTP_201_CREATED)
async def create_prompt_run(
    task_id: UUID,
    body: PromptRunCreateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    prompt_run_service: PromptRunService = Depends(get_prompt_run_service),
) -> PromptRunResponse:
    return await prompt_run_service.create_run(current_user.id, task_id, body)


@router.post("/{task_id}/clarify", response_model=TaskResponse)
async def clarify_task(
    task_id: UUID,
    body: TaskClarifyRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    task_service: TaskService = Depends(get_task_service),
) -> TaskResponse:
    return await task_service.clarify_task(current_user.id, task_id, body)
