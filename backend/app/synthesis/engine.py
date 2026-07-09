"""Synthesis Engine — orchestrates the full per-task pipeline.

Pipeline:
  1. Parse / enrich error context (stack trace → file anchors)
  2. Gather hot context from Redis
  3. Retrieve candidates (multi-signal, deterministic)
  4. Pack context (tiered, token-budgeted)
  5. Locate (one Gemini call → ChangePlan)
  6. Validate (ground-truth check, scope policy)
  7. Re-locate once if >40% targets invalid
  8. Compile (deterministic template → paste-ready prompt)
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.repositories.project_repository import ProjectRepository
from app.schemas.synthesis import (
    ChangePlan,
    ErrorContext,
    PackedContext,
    SynthesizeRequest,
    SynthesizeResponse,
    TicketContext,
)
from app.sync.hot_cache import get_hot_context
from app.synthesis.compiler import compile_prompt
from app.synthesis.context_packer import pack_context
from app.synthesis.locator import locate
from app.synthesis.retriever import retrieve_candidates
from app.synthesis.validator import validate_plan_for_project

logger = get_logger(__name__)


async def synthesize(
    task_id: UUID,
    project_id: UUID,
    request: SynthesizeRequest,
    session: AsyncSession,
    *,
    scope_policy: dict | None = None,
) -> SynthesizeResponse:
    """Run the full synthesis pipeline. Returns SynthesizeResponse."""

    # ── Load project metadata ────────────────────────────────────────────────
    proj_repo = ProjectRepository(session)
    project = await proj_repo.get_by_id(project_id)
    if project is None:
        raise ValueError(f"Project {project_id} not found")

    root_path = project.root_path

    # ── Step 1: Enrich error context with parsed stack trace ─────────────────
    error_ctx = request.error_context
    if error_ctx is None and request.task_type == "fix":
        # Try to detect inline stack trace in the task text
        from app.connectors.parsers.stack_trace import build_error_context
        potential = build_error_context(request.task)
        if potential.stack_frames:
            error_ctx = potential
            logger.debug("engine.auto_detected_trace", frames=len(potential.stack_frames))

    ticket_ctx: TicketContext | None = request.ticket_context

    # ── Step 2: Hot context from Redis ───────────────────────────────────────
    hot_ctx = await get_hot_context(project_id)

    # ── Step 3: Retrieve candidates ──────────────────────────────────────────
    candidates = await retrieve_candidates(
        project_id,
        request.task,
        session,
        error_context=error_ctx,
        ticket_context=ticket_ctx,
        hot_context=hot_ctx,
        limit=25,
    )
    logger.info(
        "engine.candidates",
        project_id=str(project_id),
        count=len(candidates),
        top_score=round(candidates[0].score, 4) if candidates else 0,
    )

    # ── Step 4: Pack context ─────────────────────────────────────────────────
    packed = await pack_context(
        project_id,
        request.task,
        request.task_type,
        candidates,
        session,
        root_path,
        error_context=error_ctx,
        ticket_context=ticket_ctx,
        hot_context=hot_ctx,
    )
    logger.info("engine.packed", tokens=packed.total_tokens, files=len(packed.files))

    # ── Step 5: Locate ───────────────────────────────────────────────────────
    change_plan = await locate(packed, scope_policy)
    logger.info(
        "engine.located",
        confidence=change_plan.confidence,
        primary=len(change_plan.primary_targets),
    )

    # ── Step 6: Validate ─────────────────────────────────────────────────────
    validation = await validate_plan_for_project(
        change_plan,
        project_id,
        session,
        scope_policy=scope_policy,
    )

    # ── Step 7: Re-locate once if too many invalid targets ───────────────────
    if validation.needs_re_locate:
        logger.info(
            "engine.re_locate",
            invalid_ratio=round(validation.invalid_ratio, 2),
        )
        change_plan = await locate(packed, scope_policy)
        validation = await validate_plan_for_project(
            change_plan,
            project_id,
            session,
            scope_policy=scope_policy,
        )

    final_plan = validation.plan

    # ── Step 8: Compile ──────────────────────────────────────────────────────
    prompt_text = compile_prompt(final_plan, packed, request.output_format)

    total_targets = len(final_plan.primary_targets) + len(final_plan.secondary_targets)

    return SynthesizeResponse(
        task_id=task_id,
        project_id=project_id,
        prompt=prompt_text,
        change_plan=final_plan,
        confidence=final_plan.confidence,
        clarifying_questions=final_plan.clarifying_questions,
        tokens_estimated=packed.total_tokens,
        targets_count=total_targets,
    )
