from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import enforce_auth_write_rate_limit, enforce_gpt_rate_limit, get_current_user
from app.api.intelligence_dependencies import get_gpt_integration_service, get_project_repository
from app.db.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.schemas.gpt import (
    GPTCompleteSessionRequest,
    GPTContextRequest,
    GPTContextResponse,
    GPTContextSymbol,
    GPTManualCompleteRequest,
    GPTProjectSummary,
    GPTSessionListItem,
    GPTSessionResponse,
)
from app.services.gpt_integration_service import GPTIntegrationService

router = APIRouter(prefix="/gpt", tags=["gpt"])


@router.get("/projects", response_model=list[GPTProjectSummary])
async def list_my_projects(
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> list[GPTProjectSummary]:
    projects = await project_repository.list_for_user(current_user.id, limit=200)
    return [GPTProjectSummary.model_validate(p) for p in projects]


@router.post("/context", response_model=GPTContextResponse)
async def get_context(
    body: GPTContextRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTContextResponse:
    result = await gpt_service.get_context(
        current_user.id,
        project_id=body.project_id,
        project_name=body.project_name,
        query=body.query,
        limit=body.limit,
        external_conversation_id=body.external_conversation_id,
    )
    return GPTContextResponse(
        session_id=result["session"].id,
        project_id=result["project"].id,
        project_name=result["project"].name,
        query=body.query,
        symbols=[GPTContextSymbol(**s) for s in result["symbols"]],
    )


@router.post("/sessions/{session_id}/complete", response_model=GPTSessionResponse)
async def complete_session(
    session_id: UUID,
    body: GPTCompleteSessionRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTSessionResponse:
    session = await gpt_service.complete_session(current_user.id, session_id, body.response_summary)
    return GPTSessionResponse(
        session_id=session.id, status=session.status, completed_at=session.completed_at
    )


@router.get("/sessions", response_model=list[GPTSessionListItem])
async def list_my_sessions(
    status_filter: str | None = Query(default=None, alias="status"),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> list[GPTSessionListItem]:
    sessions = await gpt_service.list_sessions(current_user.id, status=status_filter)
    return [GPTSessionListItem.model_validate(s) for s in sessions]


@router.post(
    "/sessions/manual-complete",
    response_model=GPTSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def manual_complete_session(
    body: GPTManualCompleteRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTSessionResponse:
    session = await gpt_service.manual_complete(current_user.id, body)
    return GPTSessionResponse(
        session_id=session.id, status=session.status, completed_at=session.completed_at
    )
