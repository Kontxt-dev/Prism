"""Pull ticket / monitored_by / logs_to neighbors for log digest hits."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import WorkRelationType

_REL_TYPES = frozenset(
    {
        WorkRelationType.RELATES_TO.value,
        WorkRelationType.LOGS_TO.value,
        WorkRelationType.MONITORED_BY.value,
    }
)
_MAX_NEIGHBORS = 8
_LOG_PROVIDERS = ("elasticsearch", "splunk")


async def load_obs_neighbors(
    session: AsyncSession,
    project_id: UUID,
    log_hits: list[dict[str, Any]],
    *,
    limit: int = _MAX_NEIGHBORS,
) -> list[dict[str, Any]]:
    """Best-effort neighbors for digest/log entities referenced by assembler hits."""
    from app.repositories.work_repository import WorkEntityRepository, WorkRelationRepository

    if not log_hits:
        return []
    entities = WorkEntityRepository(session)
    relations = WorkRelationRepository(session)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    external_ids: list[str] = []
    for hit in log_hits[:12]:
        if not isinstance(hit, dict):
            continue
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        eid = meta.get("external_id") or hit.get("name")
        if eid and str(eid) not in external_ids:
            external_ids.append(str(eid))

    for ext in external_ids[:6]:
        match = None
        for provider in _LOG_PROVIDERS:
            match = await entities.get_by_external_id(project_id, provider, ext)
            if match is not None:
                break
        if match is None:
            match = await entities.get_log_by_external_id(project_id, ext)
        if match is None:
            continue
        edges = await relations.list_neighbors(
            match.id, relation_types=list(_REL_TYPES)
        )
        other_ids = []
        edge_by_other: dict[Any, Any] = {}
        for edge in edges:
            other_id = (
                edge.to_entity_id
                if edge.from_entity_id == match.id
                else edge.from_entity_id
            )
            other_ids.append(other_id)
            edge_by_other[other_id] = edge
        if not other_ids:
            continue
        others = await entities.get_by_ids(other_ids)
        for other in others:
            edge = edge_by_other.get(other.id)
            if edge is None:
                continue
            rel_type = edge.relation_type
            key = f"{rel_type}:{other.id}"
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "relation_type": rel_type,
                    "confidence": edge.confidence,
                    "entity_type": other.entity_type,
                    "title": other.title,
                    "external_id": other.external_id,
                    "provider": other.provider,
                    "external_url": other.external_url,
                    "status": other.status,
                }
            )
            if len(out) >= limit:
                return out
    return out
