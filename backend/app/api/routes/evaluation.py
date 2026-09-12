"""Evaluation API routes for continuous measurement."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_db
from app.context.assembler import ContextAssembler
from app.core.access import load_project_for_user
from app.db.models.user import User
from app.evaluation.runner import EvalRunner
from app.evaluation.schemas import EvalQuery, EvalReport
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.services import QueryService
from app.work.recall.service import WorkRecallService

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


def _work_recall_factory(session: AsyncSession):
    return WorkRecallService(session)


@router.post("/run", response_model=EvalReport)
async def run_evaluation(
    queries: list[EvalQuery],
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> EvalReport:
    """Run evaluation harness on a set of queries."""
    seen: set[UUID] = set()
    for query in queries:
        pid = UUID(str(query.project_id))
        if pid in seen:
            continue
        seen.add(pid)
        await load_project_for_user(session, current_user.id, pid)

    query_service = QueryService(get_intelligence_repository())
    assembler = ContextAssembler(
        query_service=query_service,
        memory_service=None,
        work_recall_factory=_work_recall_factory,
    )

    runner = EvalRunner(
        session=session,
        assembler=assembler,
        work_recall_factory=_work_recall_factory,
    )

    return await runner.run_eval_set(queries)


@router.get("/history")
async def get_eval_history(
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """Get historical evaluation results (placeholder)."""
    return []
