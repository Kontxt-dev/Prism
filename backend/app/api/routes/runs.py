from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    get_current_user,
    get_prompt_run_service,
)
from app.db.models.user import User
from app.schemas.prompt_run import PromptNodeResponse, PromptRunResponse
from app.services.prompt_run_service import PromptRunService

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get("/{run_id}", response_model=PromptRunResponse)
async def get_prompt_run(
    run_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    prompt_run_service: PromptRunService = Depends(get_prompt_run_service),
) -> PromptRunResponse:
    return await prompt_run_service.get_run(current_user.id, run_id)


@router.get("/{run_id}/nodes", response_model=list[PromptNodeResponse])
async def list_prompt_run_nodes(
    run_id: UUID,
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    prompt_run_service: PromptRunService = Depends(get_prompt_run_service),
) -> list[PromptNodeResponse]:
    return await prompt_run_service.list_run_nodes(current_user.id, run_id)
