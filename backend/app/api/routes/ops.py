"""Ops health dashboard API — retrieval, sync, indexing, DLQ."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_db
from app.db.models.project import Project
from app.db.models.project_binding import ProjectBinding
from app.db.models.sync_job import SyncJob
from app.db.models.user import User
from app.db.models.work_entity import WorkEntity
from app.infrastructure.redis_client import get_redis
from app.intelligence.dependencies import get_intelligence_repository
from app.work.binding_service import WORK_SYNC_QUEUE

WORK_SYNC_DLQ = "work:sync:dlq"

router = APIRouter(prefix="/ops", tags=["ops"])


@router.get("/health")
async def ops_health(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Aggregate health for the signed-in user's projects."""
    projects = (
        await db.execute(select(Project).where(Project.user_id == current_user.id))
    ).scalars().all()
    project_ids = [p.id for p in projects]

    bindings = []
    if project_ids:
        bindings = (
            await db.execute(
                select(ProjectBinding).where(
                    ProjectBinding.project_id.in_(project_ids),
                    ProjectBinding.is_active.is_(True),
                )
            )
        ).scalars().all()

    failed_jobs = 0
    if bindings:
        binding_ids = [b.id for b in bindings]
        failed_jobs = (
            await db.execute(
                select(func.count())
                .select_from(SyncJob)
                .where(
                    SyncJob.binding_id.in_(binding_ids),
                    SyncJob.status == "failed",
                )
            )
        ).scalar_one()

    entity_count = 0
    if project_ids:
        entity_count = (
            await db.execute(
                select(func.count())
                .select_from(WorkEntity)
                .where(
                    WorkEntity.project_id.in_(project_ids),
                    WorkEntity.tombstoned_at.is_(None),
                )
            )
        ).scalar_one()

    redis = get_redis()
    dlq_len = int(await redis.llen(WORK_SYNC_DLQ) or 0)

    intel = get_intelligence_repository()
    index_rows: list[dict[str, Any]] = []
    for p in projects[:20]:
        try:
            status = intel.get_project_index(str(p.id))
        except Exception:
            status = None
        index_rows.append(
            {
                "project_id": str(p.id),
                "name": p.name,
                "index_status": (status or {}).get("status") if isinstance(status, dict) else status,
            }
        )

    return {
        "status": "degraded" if failed_jobs or dlq_len else "ok",
        "projects": len(projects),
        "active_bindings": len(bindings),
        "work_entities": entity_count,
        "failed_sync_jobs": int(failed_jobs or 0),
        "dlq_depth": dlq_len,
        "bindings": [
            {
                "id": str(b.id),
                "project_id": str(b.project_id),
                "provider": b.provider,
                "sync_status": b.sync_status,
                "last_error": b.last_error,
            }
            for b in bindings
        ],
        "indexing": index_rows,
    }


@router.get("/dlq")
async def list_dlq(
    current_user: User = Depends(get_current_user),
    limit: int = 50,
) -> dict[str, Any]:
    redis = get_redis()
    raw_items = await redis.lrange(WORK_SYNC_DLQ, 0, max(0, limit - 1))
    items: list[dict[str, Any]] = []
    for raw in raw_items or []:
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw}
        items.append(payload)
    return {"count": len(items), "items": items}


@router.post("/dlq/retry")
async def retry_dlq(
    current_user: User = Depends(get_current_user),
    max_items: int = 20,
) -> dict[str, Any]:
    """Move up to max_items from DLQ back onto the sync queue."""
    redis = get_redis()
    moved = 0
    for _ in range(max_items):
        raw = await redis.lpop(WORK_SYNC_DLQ)
        if raw is None:
            break
        await redis.rpush(WORK_SYNC_QUEUE, raw)
        moved += 1
    return {"retried": moved}


@router.delete("/dlq")
async def clear_dlq(
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    redis = get_redis()
    deleted = await redis.delete(WORK_SYNC_DLQ)
    return {"cleared": bool(deleted)}
