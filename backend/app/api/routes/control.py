"""Control plane API — compose execution contracts + overbuild review."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.dependencies import enforce_gpt_rate_limit, get_current_user
from app.api.intelligence_dependencies import get_gpt_integration_service
from app.control.review import review_diff
from app.db.models.user import User
from app.services.gpt_integration_service import GPTIntegrationService

router = APIRouter(prefix="/control", tags=["control"])


class ComposeRequest(BaseModel):
    project_id: UUID | None = None
    project_name: str | None = Field(default=None, max_length=255)
    query: str = Field(..., min_length=1, max_length=8000)
    provider: str = Field(default="control", max_length=32)
    limit: int = Field(default=12, ge=1, le=20)


class ReviewDiffRequest(BaseModel):
    diff: str = Field(..., min_length=1, max_length=500_000)
    max_files_hint: int = Field(default=4, ge=1, le=40)
    session_id: UUID | None = None
    decisions: list[str] = Field(default_factory=list)


@router.post("/compose")
async def compose_control(
    body: ComposeRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> dict[str, Any]:
    result = await gpt_service.get_context(
        current_user.id,
        project_id=body.project_id,
        project_name=body.project_name,
        query=body.query,
        limit=body.limit,
        provider=body.provider,
    )
    return {
        "session_id": str(result["session"].id),
        "project_id": str(result["project"].id),
        "project_name": result["project"].name,
        "query": body.query,
        "intent": result.get("intent"),
        "spec": result.get("spec"),
        "anchors": result.get("anchors"),
        "formatted_prompt": result.get("formatted_prompt") or "",
        "contract_kind": result.get("contract_kind"),
        "confidence": float(result.get("confidence") or 0.0),
        "needs_grill": bool(result.get("needs_grill")),
        "grill_questions": result.get("grill_questions") or [],
        "warnings": result.get("warnings") or [],
        "pack": result.get("pack"),
        "symbols": result.get("symbols") or [],
    }


@router.post("/review-diff")
async def review_control_diff(
    body: ReviewDiffRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> dict[str, Any]:
    result = review_diff(body.diff, max_files_hint=body.max_files_hint)
    # Optional: sync decisions into session memory (SpecStory lesson)
    if body.session_id and body.decisions:
        try:
            summary = "Decisions: " + "; ".join(body.decisions[:12])
            await gpt_service.complete_session(
                current_user.id,
                body.session_id,
                summary,
                decisions=body.decisions,
            )
        except Exception:  # noqa: BLE001 — review still succeeds
            pass
    return {
        "delete_candidates": result.delete_candidates,
        "warnings": result.warnings,
        "summary": result.summary,
        "overbuild_score": result.overbuild_score,
    }
