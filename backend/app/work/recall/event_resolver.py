from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import WorkEntityType, WorkProvider
from app.core.logging import get_logger
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.repositories.work_repository import ProjectBindingRepository, WorkEntityRepository
from app.work.adapters.elasticsearch.normalizer import DEFAULT_FIELD_MAP, ElasticsearchNormalizer
from app.work.adapters.elasticsearch.service import ElasticsearchService
from app.work.adapters.elasticsearch.signatures import digests_from_raw_hits

logger = get_logger(__name__)

_MAX_HITS = 40
_CACHE_LIMIT = 20
_WARM_DIGEST_CAP = 5

_LAST_HOUR_RE = re.compile(r"\b(last\s+hour|past\s+hour|1h)\b", re.I)
_YESTERDAY_RE = re.compile(r"\byesterday\b", re.I)
_RECENTLY_RE = re.compile(r"\b(recently|recent)\b", re.I)
_LAST_N_HOURS_RE = re.compile(r"\b(?:last|past)\s+(\d+)\s+hours?\b", re.I)
_LAST_N_DAYS_RE = re.compile(r"\b(?:last|past)\s+(\d+)\s+days?\b", re.I)
_DEBUG_WINDOW_RE = re.compile(
    r"\b(fail(?:ed|ure|ing)?|error|errors|exception|crash|timeout|logs?|traceback|panic|5xx)\b",
    re.I,
)
_STRONG_INCIDENT_RE = re.compile(
    r"\b(error|errors|exception|crash|timeout|5xx|incident|traceback|stacktrace|panic)\b",
    re.I,
)

_QUERY_STOP = {
    "the",
    "a",
    "an",
    "what",
    "why",
    "how",
    "did",
    "does",
    "is",
    "are",
    "was",
    "were",
    "in",
    "on",
    "for",
    "from",
    "with",
    "about",
    "please",
    "show",
    "me",
    "logs",
    "log",
    "elasticsearch",
    "kibana",
    "yesterday",
    "today",
    "last",
    "hour",
    "hours",
    "day",
    "days",
    "past",
    "recent",
    "recently",
    "can",
    "you",
    "tell",
    "able",
    "check",
    "encountered",
    "app",
    "my",
    "i",
    "am",
    "not",
    "to",
    "of",
    "and",
    "or",
    "when",
    "while",
    "into",
    "this",
    "that",
    "have",
    "has",
    "had",
    "get",
    "got",
}


def _time_range_gte(query: str) -> str:
    q = query or ""
    if _LAST_HOUR_RE.search(q):
        return "now-1h"
    m = _LAST_N_HOURS_RE.search(q)
    if m:
        hours = min(int(m.group(1)), 168)
        return f"now-{hours}h"
    if _YESTERDAY_RE.search(q):
        return "now-1d/d"
    m = _LAST_N_DAYS_RE.search(q)
    if m:
        days = min(int(m.group(1)), 30)
        return f"now-{days}d"
    if _RECENTLY_RE.search(q):
        return "now-7d"
    if _DEBUG_WINDOW_RE.search(q):
        return "now-7d"
    return "now-24h"


def _query_terms(query: str) -> str:
    """Strip chat filler; keep entity-ish tokens; fall back for thin debug asks."""
    tokens = re.findall(r"[A-Za-z0-9_./:-]+", query or "")
    kept: list[str] = []
    for t in tokens:
        low = t.lower()
        if low in _QUERY_STOP:
            continue
        if len(low) < 4 and not any(c.isdigit() for c in low):
            continue
        kept.append(t)
        if len(kept) >= 12:
            break
    debugish = bool(_DEBUG_WINDOW_RE.search(query or ""))
    if len(kept) < 2 and debugish:
        base = " OR ".join(kept) if kept else ""
        fallback = "error OR exception OR traceback OR fail*"
        return f"{base} OR {fallback}".strip(" OR") if base else fallback
    if not kept:
        return "error OR exception OR timeout OR panic OR traceback OR 500"
    return " OR ".join(kept)


def _should_apply_level_filter(query: str, field_map: dict[str, Any]) -> bool:
    """Level filter only when binding explicitly sets min_level or query is strong-incident."""
    explicit = (field_map.get("min_level") or "").strip().lower()
    if explicit in {"error", "fatal", "critical"}:
        return True
    # "fail" alone is not enough — many apps log failures at info with message text.
    if _STRONG_INCIDENT_RE.search(query or ""):
        return True
    return False


def _empty_status(
    *,
    status: str,
    query: str,
    index_pattern: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "hits": [],
        "status": status,
        "index_pattern": index_pattern,
        "time_gte": _time_range_gte(query),
        "query_terms": _query_terms(query),
        "error": error,
        "hit_count": 0,
    }


class EventResolver:
    """Live Elasticsearch log fetch with digest-cache fallback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._bindings = ProjectBindingRepository(session)
        self._entities = WorkEntityRepository(session)
        self._es = ElasticsearchService(OAuthConnectionRepository(session))
        self._normalizer = ElasticsearchNormalizer()

    async def resolve(
        self,
        project_id: UUID,
        *,
        user_id: UUID,
        query: str,
        warm_cache: bool = True,
    ) -> dict[str, Any]:
        binding = await self._active_es_binding(project_id)
        if binding is None:
            return _empty_status(status="no_binding", query=query)

        meta = dict(binding.external_meta_json or {})
        # Do not inherit a default min_level from DEFAULT_FIELD_MAP — only binding meta.
        field_map = {**DEFAULT_FIELD_MAP, **(meta.get("field_map") or {})}
        field_map.pop("min_level", None)
        if meta.get("min_level"):
            field_map["min_level"] = meta["min_level"]
        kibana_url = meta.get("kibana_url") or meta.get("site_url")
        index_pattern = binding.external_resource_id
        time_gte = _time_range_gte(query)
        terms = _query_terms(query)

        try:
            hits = await self._live_search(
                user_id=user_id,
                index_pattern=index_pattern,
                field_map=field_map,
                query=query,
            )
        except Exception as exc:
            logger.warning(
                "event_resolver.live_failed",
                project_id=str(project_id),
                error=str(exc),
            )
            cached = await self._cache_hits(project_id)
            if cached:
                return {
                    "hits": cached,
                    "status": "stale_cache",
                    "index_pattern": index_pattern,
                    "time_gte": time_gte,
                    "query_terms": terms,
                    "error": str(exc),
                    "hit_count": len(cached),
                }
            return _empty_status(
                status="live_failed",
                query=query,
                index_pattern=index_pattern,
                error=str(exc),
            )

        if not hits:
            return {
                "hits": [],
                "status": "empty_search",
                "index_pattern": index_pattern,
                "time_gte": time_gte,
                "query_terms": terms,
                "error": None,
                "hit_count": 0,
            }

        entities = [
            self._normalizer.normalize_hit(h, field_map=field_map, kibana_url=kibana_url)
            for h in hits
        ]
        assembler_hits = [
            self._normalizer.to_assembler_hit(e, score=max(0.5, 0.95 - i * 0.01), source="live")
            for i, e in enumerate(entities)
        ]

        if warm_cache:
            try:
                await self._warm_digests(
                    binding,
                    hits=hits,
                    field_map=field_map,
                    kibana_url=kibana_url,
                    index_pattern=index_pattern,
                )
            except Exception as exc:
                logger.warning("event_resolver.warm_failed", error=str(exc))

        return {
            "hits": assembler_hits,
            "status": "ok",
            "index_pattern": index_pattern,
            "time_gte": time_gte,
            "query_terms": terms,
            "error": None,
            "hit_count": len(assembler_hits),
        }

    async def _live_search(
        self,
        *,
        user_id: UUID,
        index_pattern: str,
        field_map: dict[str, Any],
        query: str,
    ) -> list[dict[str, Any]]:
        ts_field = field_map.get("timestamp_field") or "@timestamp"
        message_field = field_map.get("message_field") or "message"
        level_field = field_map.get("level_field") or "log.level"
        stack_field = field_map.get("stack_field") or "error.stack_trace"
        service_field = field_map.get("service_field") or "service.name"
        exception_field = field_map.get("exception_field") or "error.type"
        gte = _time_range_gte(query)
        terms = _query_terms(query)
        filters: list[dict[str, Any]] = [
            {"range": {ts_field: {"gte": gte, "lte": "now"}}},
        ]
        must: list[dict[str, Any]] = [
            {
                "query_string": {
                    "query": terms,
                    "fields": [message_field, stack_field, exception_field, service_field],
                    "default_operator": "OR",
                    "lenient": True,
                }
            }
        ]
        if _should_apply_level_filter(query, field_map):
            filters.append(
                {
                    "bool": {
                        "should": [
                            {
                                "terms": {
                                    level_field: [
                                        "error",
                                        "fatal",
                                        "critical",
                                        "ERROR",
                                        "FATAL",
                                        "CRITICAL",
                                    ]
                                }
                            },
                            {"match": {message_field: "exception OR error OR panic OR traceback"}},
                        ],
                        "minimum_should_match": 1,
                    }
                }
            )

        dsl = {
            "sort": [{ts_field: "desc"}, {"_doc": "asc"}],
            "query": {"bool": {"filter": filters, "must": must}},
            "_source": [
                ts_field,
                message_field,
                level_field,
                service_field,
                stack_field,
                exception_field,
                "trace.id",
            ],
        }
        return await self._es.search(
            user_id,
            index_pattern=index_pattern,
            query_dsl=dsl,
            size=_MAX_HITS,
        )

    async def _cache_hits(self, project_id: UUID) -> list[dict[str, Any]]:
        rows = await self._entities.list_for_project(
            project_id,
            entity_type=WorkEntityType.LOG.value,
            limit=_CACHE_LIMIT,
        )
        es_rows = [r for r in rows if r.provider == WorkProvider.ELASTICSEARCH.value]
        hits: list[dict[str, Any]] = []
        for i, row in enumerate(es_rows):
            from app.work.adapters.base import NormalizedWorkEntity

            entity = NormalizedWorkEntity(
                entity_type=row.entity_type,
                provider=row.provider,
                external_id=row.external_id,
                title=row.title,
                body_raw=row.body_raw,
                status=row.status,
                external_url=row.external_url,
                metadata_json=row.metadata_json or {},
                source_updated_at=row.source_updated_at,
            )
            hit = self._normalizer.to_assembler_hit(
                entity, score=max(0.4, 0.75 - i * 0.02), source="stale_cache"
            )
            hit["summary"] = (
                f"[stale cache — Elasticsearch unreachable] {entity.title or entity.external_id}"
            )
            hits.append(hit)
        if hits:
            logger.info(
                "event_resolver.cache_fallback",
                project_id=str(project_id),
                count=len(hits),
            )
        return hits

    async def _warm_digests(
        self,
        binding: Any,
        *,
        hits: list[dict[str, Any]],
        field_map: dict[str, Any],
        kibana_url: str | None,
        index_pattern: str,
    ) -> None:
        digests = digests_from_raw_hits(
            hits,
            field_map=field_map,
            index_pattern=index_pattern,
            kibana_url=kibana_url,
            cap=_WARM_DIGEST_CAP,
        )
        if not digests:
            return
        from app.work.sync_orchestrator import SyncOrchestrator

        orchestrator = SyncOrchestrator(self._session)
        await orchestrator.persist_normalized_entities(
            binding, digests, reconcile_tombstones=False
        )

    async def _active_es_binding(self, project_id: UUID):
        bindings = await self._bindings.get_for_project(project_id)
        for binding in bindings:
            if (
                binding.is_active
                and binding.provider == WorkProvider.ELASTICSEARCH.value
            ):
                return binding
        return None
