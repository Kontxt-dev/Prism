"""Kontxt App Eval HTTP API. Distinct from retrieval eval routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.api.dependencies import enforce_gpt_rate_limit, get_current_user, get_db
from app.config import settings
from app.core.exceptions import NotFoundError
from app.db.models.user import User
from app.project_eval.schemas import CreateRunRequest, EnhanceHandoffRequest, TriageRequest
from app.project_eval.service import ProjectEvalService, _finding_payload, _run_payload
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/projects/{project_id}/eval", tags=["project-eval"])


async def _service(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectEvalService:
    if not settings.project_eval_enabled:
        raise NotFoundError("Eval", str(project_id))
    return ProjectEvalService(db)


@router.post("/runs", status_code=202)
async def create_run(
    project_id: UUID,
    body: CreateRunRequest,
    _rate: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not settings.project_eval_enabled:
        raise NotFoundError("Eval", str(project_id))
    run, cached = await ProjectEvalService(db).create_run(
        current_user,
        project_id,
        scope=body.scope,
        base_ref=body.base_ref,
        head_ref=body.head_ref,
        path_prefixes=body.path_prefixes,
        force=body.force,
    )
    payload = _run_payload(run)
    if cached:
        return JSONResponse(status_code=200, content=payload)
    return JSONResponse(status_code=202, content=payload)


@router.get("/runs/latest")
async def get_latest_run(
    project_id: UUID,
    scope: str = Query(default="my_changes"),
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    run = await service.get_latest_run(current_user, project_id, scope=scope)
    if run is None:
        raise NotFoundError("EvalRun", f"latest:{scope}")
    return _run_payload(run)


@router.get("/runs/{run_id}")
async def get_run(
    project_id: UUID,
    run_id: UUID,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    run = await service.get_run(current_user, project_id, run_id)
    return _run_payload(run)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    project_id: UUID,
    run_id: UUID,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    run = await service.cancel(current_user, project_id, run_id)
    return _run_payload(run)


@router.get("/runs/{run_id}/findings")
async def list_findings(
    project_id: UUID,
    run_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None,
    area: str | None = None,
    severity: str | None = None,
    path_prefix: str | None = None,
    verdict: str | None = None,
    this_diff: bool = False,
    work_key: str | None = None,
    live_source: str | None = None,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    return await service.list_findings(
        current_user,
        project_id,
        run_id,
        limit=limit,
        cursor=cursor,
        area=area,
        severity=severity,
        path_prefix=path_prefix,
        verdict=verdict,
        this_diff=this_diff,
        work_key=work_key,
        live_source=live_source,
    )


@router.get("/team-report")
async def team_report(
    project_id: UUID,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    return await service.team_report(current_user, project_id)


@router.post("/runs/{run_id}/publish")
async def publish_run(
    project_id: UUID,
    run_id: UUID,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    run = await service.publish(current_user, project_id, run_id)
    return _run_payload(run)


@router.post("/findings/{finding_id}/triage")
async def triage_finding(
    project_id: UUID,
    finding_id: UUID,
    body: TriageRequest,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    row = await service.triage(
        current_user, project_id, finding_id, status=body.status, note=body.note
    )
    return _finding_payload(row)


@router.post("/findings/{finding_id}/chat")
async def handoff_chat(
    project_id: UUID,
    finding_id: UUID,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    return await service.handoff_chat(current_user, project_id, finding_id)


@router.post("/findings/{finding_id}/enhance")
async def handoff_enhance(
    project_id: UUID,
    finding_id: UUID,
    body: EnhanceHandoffRequest | None = None,
    service: ProjectEvalService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    extra = None
    if body and body.finding_ids:
        extra = [UUID(x) for x in body.finding_ids]
    return await service.handoff_enhance(current_user, project_id, finding_id, extra)
