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
    GPTLogEvent,
    GPTManualCompleteRequest,
    GPTMemoryHit,
    GPTProjectSummary,
    GPTSessionListItem,
    GPTSessionListResponse,
    GPTSessionResponse,
    GPTWorkItem,
)
from app.services.gpt_integration_service import GPTIntegrationService

router = APIRouter(prefix="/gpt", tags=["gpt"])


@router.get("/projects", response_model=list[GPTProjectSummary])
async def list_my_projects(
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> list[GPTProjectSummary]:
    projects = await project_repository.list_for_user_or_member(current_user.id, limit=200)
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
    from app.context.prompt_block import format_context_block

    evidence_payload = {
        "project_name": result["project"].name,
        "query_class": result.get("query_class"),
        "confidence": float(result.get("confidence") or 0.0),
        "symbols": result.get("symbols") or [],
        "memories": result.get("memories") or [],
        "work_items": result.get("work_items") or [],
        "log_events": result.get("log_events") or [],
        "warnings": result.get("warnings") or [],
        "pack": result.get("pack") or {},
        "answerability": result.get("answerability"),
        "retrieval_trace": result.get("retrieval_trace") or {},
        "instructions": result.get("instructions"),
    }
    evidence_text = (format_context_block(evidence_payload) or "").strip() or None
    return GPTContextResponse(
        session_id=result["session"].id,
        project_id=result["project"].id,
        project_name=result["project"].name,
        query=body.query,
        symbols=[GPTContextSymbol(**s) for s in result["symbols"]],
        memories=[GPTMemoryHit(**_memory_payload(m)) for m in result.get("memories") or []],
        work_items=[GPTWorkItem(**w) for w in result.get("work_items") or []],
        log_events=[GPTLogEvent(**e) for e in result.get("log_events") or []],
        warnings=result.get("warnings") or [],
        confidence=float(result.get("confidence") or 0.0),
        query_class=result.get("query_class"),
        pack=result.get("pack"),
        answerability=result.get("answerability"),
        retrieval_trace=result.get("retrieval_trace"),
        evidence_text=evidence_text,
        instructions=result.get("instructions")
        or GPTContextResponse.model_fields["instructions"].default,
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


@router.get("/sessions", response_model=GPTSessionListResponse)
async def list_my_sessions(
    status_filter: str | None = Query(default=None, alias="status"),
    provider: str | None = Query(default=None),
    project_id: UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTSessionListResponse:
    sessions, total = await gpt_service.search_sessions(
        current_user.id,
        status=status_filter,
        provider=provider,
        project_id=project_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    return GPTSessionListResponse(
        items=[GPTSessionListItem.model_validate(s) for s in sessions],
        total=total,
        limit=limit,
        offset=offset,
    )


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


@router.get("/sessions/memory-search")
async def search_session_memory(
    project_id: UUID = Query(...),
    query: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(default=10, ge=1, le=50),
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> list[dict]:
    """Semantic search over completed session memory + facts."""
    return await gpt_service.search_chat_memory(
        current_user.id, project_id=project_id, query=query, limit=limit
    )


@router.get("/sessions/{session_id}", response_model=GPTSessionListItem)
async def get_session_detail(
    session_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTSessionListItem:
    session = await gpt_service.get_session(current_user.id, session_id)
    return GPTSessionListItem.model_validate(session)


@router.get("/sessions/{session_id}/detail")
async def get_session_full_detail(
    session_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> dict:
    session = await gpt_service.get_session(current_user.id, session_id)
    facts: list[dict] = []
    if gpt_service._memory and hasattr(gpt_service._memory, "list_facts_for_session"):
        facts = await gpt_service._memory.list_facts_for_session(session.id)
    return {
        "id": str(session.id),
        "project_id": str(session.project_id),
        "provider": session.provider,
        "query_text": session.query_text,
        "response_summary": session.response_summary,
        "status": session.status,
        "sync_method": session.sync_method,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "completed_at": session.completed_at.isoformat() if session.completed_at else None,
        "retrieved_context": session.retrieved_context,
        "facts": facts,
    }


def _memory_payload(m: dict) -> dict:
    return {
        "kind": m.get("kind") or ("fact" if m.get("fact_text") else "episode"),
        "session_id": str(m["session_id"]) if m.get("session_id") else None,
        "provider": m.get("provider"),
        "query_text": m.get("query_text"),
        "response_summary": m.get("response_summary"),
        "fact_text": m.get("fact_text") or m.get("text"),
        "score": m.get("score"),
        "completed_at": m.get("completed_at"),
        "file_path": m.get("file_path"),
    }
