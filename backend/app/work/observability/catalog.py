"""Refresh observability catalog metadata on ES/Splunk binding sync."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import WorkEntityType, WorkProvider, WorkRelationType
from app.core.logging import get_logger
from app.db.models.project_binding import ProjectBinding
from app.work.adapters.base import NormalizedWorkEntity
from app.work.observability.catalog_routing import get_service_map
from app.work.sync_orchestrator import SyncOrchestrator

logger = get_logger(__name__)

_MAX_FIELDS = 80
_MAX_SAVED = 40

# Re-export routing helpers for callers that imported from catalog.
from app.work.observability.catalog_routing import (  # noqa: E402
    find_matching_saved_search,
    resolve_index_for_service,
)

__all__ = [
    "refresh_observability_catalog",
    "get_service_map",
    "resolve_index_for_service",
    "find_matching_saved_search",
]


async def refresh_observability_catalog(
    session: AsyncSession,
    binding: ProjectBinding,
    *,
    user_id: UUID,
    elasticsearch_service: Any | None = None,
    splunk_service: Any | None = None,
) -> dict[str, Any]:
    """Fetch indexes/fields/saved searches; store on binding + persist saved queries."""
    provider = binding.provider
    catalog: dict[str, Any] = {
        "provider": provider,
        "refreshed_at": datetime.now(UTC).isoformat(),
        "indexes": [],
        "fields": [],
        "sourcetypes": [],
        "saved_searches": [],
        "alerts": [],
    }
    entities: list[NormalizedWorkEntity] = []

    try:
        if provider == WorkProvider.ELASTICSEARCH.value and elasticsearch_service is not None:
            catalog, entities = await _catalog_elasticsearch(
                elasticsearch_service, user_id=user_id, binding=binding, catalog=catalog
            )
        elif provider == WorkProvider.SPLUNK.value and splunk_service is not None:
            catalog, entities = await _catalog_splunk(
                splunk_service, user_id=user_id, binding=binding, catalog=catalog
            )
    except Exception as exc:
        logger.warning(
            "observability.catalog_refresh_failed",
            provider=provider,
            binding_id=str(binding.id),
            error=str(exc),
        )
        catalog["error"] = str(exc)[:500]

    meta = dict(binding.external_meta_json or {})
    meta["observability_catalog"] = catalog
    # Preserve existing service_map
    if "service_map" not in meta:
        meta["service_map"] = {}
    binding.external_meta_json = meta
    await session.flush()

    if entities:
        try:
            await SyncOrchestrator(session).persist_normalized_entities(
                binding, entities, reconcile_tombstones=False
            )
            await _link_monitored_by(session, binding, entities)
        except Exception as exc:
            logger.warning("observability.catalog_persist_failed", error=str(exc))

    logger.info(
        "observability.catalog_refreshed",
        provider=provider,
        indexes=len(catalog.get("indexes") or []),
        fields=len(catalog.get("fields") or []),
        saved=len(catalog.get("saved_searches") or []),
    )
    return catalog


async def _catalog_elasticsearch(
    es: Any,
    *,
    user_id: UUID,
    binding: ProjectBinding,
    catalog: dict[str, Any],
) -> tuple[dict[str, Any], list[NormalizedWorkEntity]]:
    indices = await es.list_indices(user_id)
    catalog["indexes"] = [
        {"name": r["name"], "docs": r.get("docs"), "health": r.get("health")}
        for r in indices[:100]
    ]
    pattern = binding.external_resource_id
    field_meta = []
    if hasattr(es, "list_index_field_meta"):
        field_meta = await es.list_index_field_meta(user_id, index_pattern=pattern)
    else:
        field_meta = [
            {"name": n, "type": "unknown", "aggregatable": True}
            for n in await es.list_index_fields(user_id, index_pattern=pattern)
        ]
    fields = [str(m.get("name")) for m in field_meta if m.get("name")]
    catalog["fields"] = fields[:_MAX_FIELDS]
    catalog["field_meta"] = field_meta[:_MAX_FIELDS]
    # Merge discovered fields into field_map hints (non-destructive).
    meta = dict(binding.external_meta_json or {})
    fmap = dict(meta.get("field_map") or {})
    from app.work.observability.field_resolve import prefer_aggregatable_name

    for hint_key, candidates in (
        ("message_field", ("message", "msg", "log.original")),
        ("level_field", ("log.level", "level", "severity")),
        ("service_field", ("service.name", "service", "app")),
        ("stack_field", ("error.stack_trace", "stack_trace", "stack")),
        ("status_field", ("http.response.status_code", "status_code", "status")),
        ("route_field", ("url.path", "http.request.path", "path", "route")),
        ("exception_field", ("error.type", "exception.type", "exception")),
    ):
        if fmap.get(hint_key):
            # Still upgrade text → .keyword when catalog says so.
            upgraded = prefer_aggregatable_name(str(fmap[hint_key]), field_meta)
            if upgraded:
                fmap[hint_key] = upgraded
            continue
        for c in candidates:
            if c in fields or any(f.endswith(c) for f in fields):
                fmap[hint_key] = prefer_aggregatable_name(c, field_meta) or c
                break
    meta["field_map"] = fmap
    binding.external_meta_json = meta

    kibana_url = (binding.external_meta_json or {}).get("kibana_url") or (
        binding.external_meta_json or {}
    ).get("site_url")
    saved = await es.list_kibana_saved_searches_at(user_id, kibana_url=kibana_url)
    catalog["saved_searches"] = saved[:_MAX_SAVED]
    catalog["alerts"] = await es.list_kibana_alert_rules(user_id)
    entities = [
        _saved_search_entity(
            provider="elasticsearch",
            item=item,
            index_pattern=pattern,
        )
        for item in catalog["saved_searches"]
    ]
    return catalog, entities


async def _catalog_splunk(
    splunk: Any,
    *,
    user_id: UUID,
    binding: ProjectBinding,
    catalog: dict[str, Any],
) -> tuple[dict[str, Any], list[NormalizedWorkEntity]]:
    indexes = await splunk.list_indexes(user_id)
    catalog["indexes"] = [
        {"name": r["name"], "docs": r.get("docs"), "datatype": r.get("datatype")}
        for r in indexes[:100]
    ]
    meta = dict(binding.external_meta_json or {})
    st = meta.get("sourcetype")
    if st:
        catalog["sourcetypes"] = [st]
    else:
        catalog["sourcetypes"] = await splunk.list_sourcetypes(
            user_id, index=binding.external_resource_id
        )
    fields = await splunk.list_index_fields(
        user_id, index=binding.external_resource_id
    )
    catalog["fields"] = fields[:_MAX_FIELDS]
    from app.work.observability.splunk_template import annotate_saved_search

    saved = await splunk.list_saved_searches(user_id)
    catalog["saved_searches"] = [
        annotate_saved_search(s) for s in saved[:_MAX_SAVED]
    ]
    catalog["alerts"] = [
        s for s in catalog["saved_searches"] if s.get("is_scheduled") or s.get("alert_type")
    ]
    catalog["saved_search_policy"] = {
        "executable_oneshot": False,
        "term_seed_only": True,
        "skips_tokens": True,
        "skips_macros": True,
    }
    entities = [
        _saved_search_entity(
            provider="splunk",
            item=item,
            index_pattern=binding.external_resource_id,
        )
        for item in catalog["saved_searches"]
    ]
    return catalog, entities


def _saved_search_entity(
    *,
    provider: str,
    item: dict[str, Any],
    index_pattern: str,
) -> NormalizedWorkEntity:
    sid = str(item.get("id") or item.get("name") or item.get("title") or "saved")
    title = str(item.get("title") or item.get("name") or sid)[:500]
    search = str(item.get("search") or item.get("query") or "")
    body = "\n".join(
        [
            "Observability saved search",
            f"Provider: {provider}",
            f"Index: {index_pattern}",
            f"Title: {title}",
            f"Search:\n{search[:4000]}",
        ]
    )
    return NormalizedWorkEntity(
        entity_type=WorkEntityType.DOCUMENT.value,
        provider=provider,
        external_id=f"{provider}:saved:{sid}"[:240],
        title=title,
        body_raw=body,
        status="active",
        external_url=item.get("external_url"),
        metadata_json={
            "catalog_kind": "saved_search",
            "search": search[:4000],
            "index_pattern": index_pattern,
            "is_scheduled": bool(item.get("is_scheduled")),
            "alert_type": item.get("alert_type"),
            "owner": item.get("owner"),
            "has_tokens": bool(item.get("has_tokens")),
            "has_macros": bool(item.get("has_macros")),
            "term_seed_ok": bool(item.get("term_seed_ok", True)),
            "executable_oneshot": False,
        },
        source_updated_at=datetime.now(UTC),
    )


async def _link_monitored_by(
    session: AsyncSession,
    binding: ProjectBinding,
    entities: list[NormalizedWorkEntity],
) -> None:
    """Create monitored_by edges from a synthetic service key when service_map exists."""
    from app.repositories.work_repository import WorkEntityRepository, WorkRelationRepository

    smap = get_service_map(binding)
    if not smap or not entities:
        return
    entities_repo = WorkEntityRepository(session)
    relations = WorkRelationRepository(session)
    for svc, entry in smap.items():
        if not isinstance(entry, dict):
            continue
        idx = str(entry.get("index") or binding.external_resource_id)
        for item in entities:
            search = str((item.metadata_json or {}).get("search") or item.body_raw or "")
            if idx.lower() not in search.lower() and svc.lower() not in (
                item.title or ""
            ).lower():
                continue
            saved = await entities_repo.get_by_external_id(
                binding.project_id, item.provider, item.external_id
            )
            # Anchor: look for a LOG digest or work item titled with service — soft link
            # using document as to_entity; from_entity is first open work item mentioning service.
            # Simpler: store relation between saved search docs that share service in title.
            if saved is None:
                continue
            # Find a LOG entity for same service to hang monitored_by from.
            logs = await entities_repo.list_for_project(
                binding.project_id,
                entity_type=WorkEntityType.LOG.value,
                limit=30,
            )
            for log in logs:
                meta = log.metadata_json or {}
                if str(meta.get("service") or "").lower() != str(svc).lower():
                    continue
                await relations.upsert_relation(
                    project_id=binding.project_id,
                    from_entity_id=log.id,
                    to_entity_id=saved.id,
                    relation_type=WorkRelationType.MONITORED_BY.value,
                    confidence=0.75,
                    source="catalog",
                    evidence_json={"service": svc, "index": idx},
                )
                break
