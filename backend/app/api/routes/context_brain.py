"""Context Brain maintenance: consolidation, governance, pack replay."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.dependencies import enforce_auth_write_rate_limit, get_current_user
from app.api.intelligence_dependencies import (
    get_chat_memory_service,
    get_gpt_integration_service,
    get_project_repository,
)
from app.core.exceptions import NotFoundError
from app.db.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.services.chat_memory_service import ChatMemoryService
from app.services.gpt_integration_service import GPTIntegrationService

router = APIRouter(prefix="/context", tags=["context-brain"])


class ConsolidateRequest(BaseModel):
    project_id: UUID
    limit: int = Field(default=200, ge=10, le=1000)


@router.post("/memory/consolidate")
async def consolidate_memory(
    body: ConsolidateRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    projects: ProjectRepository = Depends(get_project_repository),
    memory: ChatMemoryService = Depends(get_chat_memory_service),
) -> dict:
    project = await projects.get_by_id_for_user(body.project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(body.project_id))
    return await memory.consolidate_facts(
        user_id=current_user.id,
        project_id=body.project_id,
        limit=body.limit,
    )


@router.get("/memory/facts")
async def list_active_facts(
    project_id: UUID = Query(...),
    limit: int = Query(default=50, ge=1, le=200),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    projects: ProjectRepository = Depends(get_project_repository),
    memory: ChatMemoryService = Depends(get_chat_memory_service),
) -> list[dict]:
    project = await projects.get_by_id_for_user(project_id, current_user.id)
    if project is None:
        raise NotFoundError("Project", str(project_id))
    return await memory.search_facts(
        user_id=current_user.id,
        project_id=project_id,
        query="",
        limit=limit,
    )


@router.get("/sessions/{session_id}/pack")
async def replay_session_pack(
    session_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> dict:
    """Return stored pack + retrieval_trace for a session (no re-retrieval)."""
    session = await gpt.get_session(current_user.id, session_id)
    ctx = session.retrieved_context if isinstance(session.retrieved_context, dict) else {}
    return {
        "session_id": str(session_id),
        "query": session.query_text or ctx.get("query"),
        "confidence": ctx.get("confidence"),
        "query_class": ctx.get("query_class"),
        "warnings": ctx.get("warnings") or [],
        "pack": ctx.get("pack"),
        "answerability": ctx.get("answerability"),
        "retrieval_trace": ctx.get("retrieval_trace"),
        "symbols": ctx.get("symbols") or [],
        "instructions": ctx.get("instructions"),
    }
