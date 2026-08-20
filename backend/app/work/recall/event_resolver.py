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
from app.work.adapters.splunk.normalizer import (
    DEFAULT_FIELD_MAP as SPLUNK_DEFAULT_FIELD_MAP,
)
from app.work.adapters.splunk.normalizer import SplunkNormalizer
from app.work.adapters.splunk.service import SplunkService, to_splunk_earliest
from app.work.adapters.splunk.signatures import digests_from_raw_results

logger = get_logger(__name__)

_MAX_HITS = 40
_CACHE_LIMIT = 20
_WARM_DIGEST_CAP = 5

_LOG_PROVIDERS = frozenset(
    {WorkProvider.ELASTICSEARCH.value, WorkProvider.SPLUNK.value}
)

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
    "splunk",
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
    if _STRONG_INCIDENT_RE.search(query or ""):
        return True
    return False


def _empty_status(
    *,
    status: str,
    query: str,
    index_pattern: str | None = None,
    error: str | None = None,
    providers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "hits": [],
        "status": status,
        "index_pattern": index_pattern,
        "time_gte": _time_range_gte(query),
        "query_terms": _query_terms(query),
        "error": error,
        "hit_count": 0,
        "providers": providers or [],
    }


def _hit_sort_key(hit: dict[str, Any]) -> tuple[float, str]:
    score = float(hit.get("score") or 0.0)
    meta = hit.get("metadata") or {}
    ts = str(meta.get("timestamp") or "")
    return (-score, ts)


class EventResolver:
    """Live log fetch across Elasticsearch + Splunk with digest-cache fallback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._bindings = ProjectBindingRepository(session)
        self._entities = WorkEntityRepository(session)
        oauth = OAuthConnectionRepository(session)
        self._es = ElasticsearchService(oauth)
        self._splunk = SplunkService(oauth)
        self._es_normalizer = ElasticsearchNormalizer()
        self._splunk_normalizer = SplunkNormalizer()

    async def resolve(
        self,
        project_id: UUID,
        *,
        user_id: UUID,
        query: str,
        warm_cache: bool = True,
    ) -> dict[str, Any]:
        bindings = await self._active_log_bindings(project_id)
        if not bindings:
            return _empty_status(
                status="no_binding",
                query=query,
            )

        time_gte = _time_range_gte(query)
        terms = _query_terms(query)
        provider_traces: list[dict[str, Any]] = []
        merged: list[dict[str, Any]] = []
        index_names: list[str] = []
        errors: list[str] = []

        any_live = False
        any_cache = False
        any_failed = False
        any_empty = False

        for binding in bindings:
            provider = binding.provider
            index_pattern = binding.external_resource_id
            index_names.append(index_pattern)
            try:
                if provider == WorkProvider.ELASTICSEARCH.value:
                    result = await self._resolve_elasticsearch(
                        binding,
                        user_id=user_id,
                        query=query,
                        warm_cache=warm_cache,
                    )
                else:
                    result = await self._resolve_splunk(
                        binding,
                        user_id=user_id,
                        query=query,
                        warm_cache=warm_cache,
                    )
            except Exception as exc:
                logger.warning(
                    "event_resolver.provider_failed",
                    provider=provider,
                    project_id=str(project_id),
                    error=str(exc),
                )
                cached = await self._cache_hits(project_id, provider=provider)
                if cached:
                    any_cache = True
                    merged.extend(cached)
                    provider_traces.append(
                        {
                            "provider": provider,
                            "status": "stale_cache",
                            "hit_count": len(cached),
                            "index": index_pattern,
                            "error": str(exc),
                        }
                    )
                else:
                    any_failed = True
                    errors.append(f"{provider}: {exc}")
                    provider_traces.append(
                        {
                            "provider": provider,
                            "status": "live_failed",
                            "hit_count": 0,
                            "index": index_pattern,
                            "error": str(exc),
                        }
                    )
                continue

            status = result["status"]
            hits = result["hits"]
            provider_traces.append(
                {
                    "provider": provider,
                    "status": status,
                    "hit_count": len(hits),
                    "index": index_pattern,
                    "error": result.get("error"),
                }
            )
            if status == "ok":
                any_live = True
                merged.extend(hits)
            elif status == "stale_cache":
                any_cache = True
                merged.extend(hits)
            elif status == "empty_search":
                any_empty = True
            elif status == "live_failed":
                any_failed = True
                if result.get("error"):
                    errors.append(f"{provider}: {result['error']}")

        merged.sort(key=_hit_sort_key)
        merged = merged[:_MAX_HITS]
        index_label = ", ".join(index_names) if index_names else None

        if merged:
            overall = "stale_cache" if (any_cache and not any_live) else "ok"
            return {
                "hits": merged,
                "status": overall,
                "index_pattern": index_label,
                "time_gte": time_gte,
                "query_terms": terms,
                "error": "; ".join(errors) if errors and overall == "stale_cache" else None,
                "hit_count": len(merged),
                "providers": provider_traces,
            }

        if any_failed and not any_empty:
            return _empty_status(
                status="live_failed",
                query=query,
                index_pattern=index_label,
                error="; ".join(errors) if errors else None,
                providers=provider_traces,
            )
        if any_empty or not any_failed:
            return {
                "hits": [],
                "status": "empty_search",
                "index_pattern": index_label,
                "time_gte": time_gte,
                "query_terms": terms,
                "error": None,
                "hit_count": 0,
                "providers": provider_traces,
            }
        return _empty_status(
            status="live_failed",
            query=query,
            index_pattern=index_label,
            error="; ".join(errors) if errors else None,
            providers=provider_traces,
        )

    async def _resolve_elasticsearch(
        self,
        binding: Any,
        *,
        user_id: UUID,
        query: str,
        warm_cache: bool,
    ) -> dict[str, Any]:
        meta = dict(binding.external_meta_json or {})
        field_map = {**DEFAULT_FIELD_MAP, **(meta.get("field_map") or {})}
        field_map.pop("min_level", None)
        if meta.get("min_level"):
            field_map["min_level"] = meta["min_level"]
        kibana_url = meta.get("kibana_url") or meta.get("site_url")
        index_pattern = binding.external_resource_id

        try:
            hits = await self._live_search_es(
                user_id=user_id,
                index_pattern=index_pattern,
                field_map=field_map,
                query=query,
            )
        except Exception as exc:
            cached = await self._cache_hits(
                binding.project_id, provider=WorkProvider.ELASTICSEARCH.value
            )
            if cached:
                return {"hits": cached, "status": "stale_cache", "error": str(exc)}
            return {"hits": [], "status": "live_failed", "error": str(exc)}

        if not hits:
            return {"hits": [], "status": "empty_search", "error": None}

        entities = [
            self._es_normalizer.normalize_hit(h, field_map=field_map, kibana_url=kibana_url)
            for h in hits
        ]
        assembler_hits = [
            self._es_normalizer.to_assembler_hit(
                e, score=max(0.5, 0.95 - i * 0.01), source="live"
            )
            for i, e in enumerate(entities)
        ]

        if warm_cache:
            try:
                digests = digests_from_raw_hits(
                    hits,
                    field_map=field_map,
                    index_pattern=index_pattern,
                    kibana_url=kibana_url,
                    cap=_WARM_DIGEST_CAP,
                )
                if digests:
                    from app.work.sync_orchestrator import SyncOrchestrator

                    await SyncOrchestrator(self._session).persist_normalized_entities(
                        binding, digests, reconcile_tombstones=False
                    )
            except Exception as exc:
                logger.warning("event_resolver.es_warm_failed", error=str(exc))

        return {"hits": assembler_hits, "status": "ok", "error": None}

    async def _resolve_splunk(
        self,
        binding: Any,
        *,
        user_id: UUID,
        query: str,
        warm_cache: bool,
    ) -> dict[str, Any]:
        meta = dict(binding.external_meta_json or {})
        field_map = {**SPLUNK_DEFAULT_FIELD_MAP, **(meta.get("field_map") or {})}
        sourcetype = meta.get("sourcetype")
        splunk_web_url = meta.get("splunk_web_url") or meta.get("site_url")
        index_name = binding.external_resource_id
        earliest = to_splunk_earliest(_time_range_gte(query))
        terms = _query_terms(query)

        try:
            rows = await self._splunk.search(
                user_id,
                index=index_name,
                terms=terms,
                earliest=earliest,
                sourcetype=sourcetype,
                size=_MAX_HITS,
            )
        except Exception as exc:
            cached = await self._cache_hits(
                binding.project_id, provider=WorkProvider.SPLUNK.value
            )
            if cached:
                return {"hits": cached, "status": "stale_cache", "error": str(exc)}
            return {"hits": [], "status": "live_failed", "error": str(exc)}

        if not rows:
            return {"hits": [], "status": "empty_search", "error": None}

        entities = [
            self._splunk_normalizer.normalize_result(
                r,
                index=index_name,
                field_map=field_map,
                splunk_web_url=splunk_web_url,
            )
            for r in rows
        ]
        assembler_hits = [
            self._splunk_normalizer.to_assembler_hit(
                e, score=max(0.5, 0.95 - i * 0.01), source="live"
            )
            for i, e in enumerate(entities)
        ]

        if warm_cache:
            try:
                digests = digests_from_raw_results(
                    rows,
                    index=index_name,
                    field_map=field_map,
                    cap=_WARM_DIGEST_CAP,
                )
                if digests:
                    from app.work.sync_orchestrator import SyncOrchestrator

                    await SyncOrchestrator(self._session).persist_normalized_entities(
                        binding, digests, reconcile_tombstones=False
                    )
            except Exception as exc:
                logger.warning("event_resolver.splunk_warm_failed", error=str(exc))

        return {"hits": assembler_hits, "status": "ok", "error": None}

    async def _live_search_es(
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
                            {
                                "match": {
                                    message_field: "exception OR error OR panic OR traceback"
                                }
                            },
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

    async def _cache_hits(
        self, project_id: UUID, *, provider: str
    ) -> list[dict[str, Any]]:
        rows = await self._entities.list_for_project(
            project_id,
            entity_type=WorkEntityType.LOG.value,
            limit=_CACHE_LIMIT,
        )
        provider_rows = [r for r in rows if r.provider == provider]
        hits: list[dict[str, Any]] = []
        normalizer: Any = (
            self._es_normalizer
            if provider == WorkProvider.ELASTICSEARCH.value
            else self._splunk_normalizer
        )
        for i, row in enumerate(provider_rows):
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
            hit = normalizer.to_assembler_hit(
                entity, score=max(0.4, 0.75 - i * 0.02), source="stale_cache"
            )
            label = (
                "Elasticsearch"
                if provider == WorkProvider.ELASTICSEARCH.value
                else "Splunk"
            )
            hit["summary"] = (
                f"[stale cache — {label} unreachable] {entity.title or entity.external_id}"
            )
            hits.append(hit)
        if hits:
            logger.info(
                "event_resolver.cache_fallback",
                project_id=str(project_id),
                provider=provider,
                count=len(hits),
            )
        return hits

    async def _active_log_bindings(self, project_id: UUID) -> list[Any]:
        bindings = await self._bindings.get_for_project(project_id)
        return [
            b
            for b in bindings
            if b.is_active and b.provider in _LOG_PROVIDERS
        ]
