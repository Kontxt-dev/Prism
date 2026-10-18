"""Incident conclusions — shared memory of RCA outcomes (not raw logs)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import WorkEntityType
from app.core.logging import get_logger
from app.db.models.project_binding import ProjectBinding
from app.db.models.work_entity import WorkEntity
from app.repositories.work_repository import WorkEntityRepository
from app.work.adapters.base import NormalizedWorkEntity
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)

_DEFAULT_TTL_DAYS = 90
_CATALOG_KIND = "incident_conclusion"


def _expired(meta: dict[str, Any]) -> bool:
    """True when past expires_at, or past created_at + default TTL if no expiry."""
    expires = meta.get("expires_at")
    if not expires and meta.get("created_at"):
        # Legacy rows without TTL — apply default window from created_at.
        expires = meta.get("created_at")
        try:
            created = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            return datetime.now(UTC) >= created + timedelta(days=_DEFAULT_TTL_DAYS)
        except ValueError:
            return True
    if not expires:
        # No provenance at all — treat as expired so recall stays clean.
        return True
    try:
        exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    except ValueError:
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    return datetime.now(UTC) >= exp


async def list_active_conclusions(
    session: AsyncSession,
    project_id: UUID,
    *,
    limit: int = 12,
    service: str | None = None,
) -> list[dict[str, Any]]:
    repo = WorkEntityRepository(session)
    docs = await repo.list_for_project(
        project_id, entity_type=WorkEntityType.DOCUMENT.value, limit=80
    )
    out: list[dict[str, Any]] = []
    for doc in docs:
        meta = doc.metadata_json or {}
        if meta.get("catalog_kind") != _CATALOG_KIND:
            continue
        if _expired(meta):
            continue
        if service and str(meta.get("service") or "").lower() != service.lower():
            # Soft: also match title/body
            blob = f"{doc.title or ''} {doc.body_raw or ''}".lower()
            if service.lower() not in blob:
                continue
        out.append(
            {
                "id": str(doc.id),
                "title": doc.title,
                "body": (doc.body_raw or "")[:800],
                "service": meta.get("service"),
                "error_signature": meta.get("error_signature"),
                "root_cause": meta.get("root_cause"),
                "ticket_key": meta.get("ticket_key"),
                "pr_url": meta.get("pr_url"),
                "confidence": meta.get("confidence"),
                "expires_at": meta.get("expires_at"),
                "external_url": doc.external_url,
            }
        )
        if len(out) >= limit:
            break
    return out


async def upsert_conclusion(
    session: AsyncSession,
    binding: ProjectBinding,
    *,
    title: str,
    body: str,
    service: str | None = None,
    error_signature: str | None = None,
    root_cause: str | None = None,
    ticket_key: str | None = None,
    pr_url: str | None = None,
    confidence: float = 0.7,
    ttl_days: int = _DEFAULT_TTL_DAYS,
) -> WorkEntity | None:
    expires = datetime.now(UTC) + timedelta(days=max(1, ttl_days))
    sig = (error_signature or title or "conclusion")[:120]
    external_id = f"{binding.provider}:incident:{sig}".replace(" ", "_")[:240]
    entity = NormalizedWorkEntity(
        entity_type=WorkEntityType.DOCUMENT.value,
        provider=binding.provider,
        external_id=external_id,
        title=(title or "Incident conclusion")[:500],
        body_raw=body[:4000],
        status="active",
        external_url=pr_url,
        metadata_json={
            "catalog_kind": _CATALOG_KIND,
            "service": service,
            "error_signature": error_signature,
            "root_cause": root_cause,
            "ticket_key": ticket_key,
            "pr_url": pr_url,
            "confidence": confidence,
            "expires_at": expires.isoformat(),
            "created_at": datetime.now(UTC).isoformat(),
        },
        source_updated_at=datetime.now(UTC),
    )
    await SyncOrchestrator(session).persist_normalized_entities(
        binding, [entity], reconcile_tombstones=False
    )
    saved = await WorkEntityRepository(session).get_by_external_id(
        binding.project_id, binding.provider, external_id
    )
    logger.info(
        "incident_memory.upserted",
        project_id=str(binding.project_id),
        external_id=external_id,
    )
    return saved


def prefer_memory_before_live(
    *,
    conclusions: list[dict[str, Any]],
    digest_hits: list[dict[str, Any]],
    plan_mode: str,
    plan: Any | None = None,
) -> bool:
    """Back-compat wrapper — prefer ``live_policy.prefer_memory``."""
    from app.work.observability.live_policy import prefer_memory
    from app.work.recall.log_query import LogQueryPlan

    resolved = plan
    if resolved is None:
        # Minimal plan from mode only (legacy callers).
        mode = "investigate" if plan_mode == "investigate" else "search"
        resolved = LogQueryPlan(mode=mode)
    return prefer_memory(
        resolved, conclusions=conclusions, digest_hits=digest_hits
    )
