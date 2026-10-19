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
from app.work.observability.live_policy import (
    DIGEST_RECALL_CAP,
    DIGEST_STORE_CAP,
    memory_status,
    prefer_memory,
)
from app.work.recall.log_query import LogQueryPlan, build_log_query_plan, parse_time_gte

logger = get_logger(__name__)

_MAX_HITS = 40
_EXEMPLAR_HITS = 8
_CACHE_LIMIT = DIGEST_RECALL_CAP
_WARM_DIGEST_CAP = min(DIGEST_RECALL_CAP, DIGEST_STORE_CAP)

_LOG_PROVIDERS = frozenset(
    {WorkProvider.ELASTICSEARCH.value, WorkProvider.SPLUNK.value}
)

_STRONG_INCIDENT_RE = re.compile(
    r"\b(error|errors|exception|crash|timeout|5\d\d|5xx|incident|traceback|stacktrace|panic)\b",
    re.I,
)

_LEVEL_FIELD_FALLBACKS = ("log.level", "level", "severity")
_ERROR_LEVEL_TERMS = (
    "error",
    "fatal",
    "critical",
    "ERROR",
    "FATAL",
    "CRITICAL",
)
_TRACE_ID_FIELDS = ("trace.id", "traceId", "request_id", "transaction.id", "req_id")
_STATUS_FIELDS = ("http.response.status_code", "status_code", "status", "http.status_code")


def _time_range_gte(query: str) -> str:
    """Backward-compatible wrapper around LogQueryPlan time parsing."""
    return parse_time_gte(query)


def _query_terms(query: str) -> str:
    """Backward-compatible wrapper — provider search string from LogQueryPlan."""
    return build_log_query_plan(query).search_terms()


def _should_apply_level_filter(query: str, field_map: dict[str, Any] | None = None) -> bool:
    """Restrict to error-ish levels only for strong-incident asks.

    Binding ``min_level`` is for cold digest sync, not live debug fan-out —
    soft failures ("not able to delete") are often WARNING on a flat ``level``
    field and must not be filtered out.
    """
    _ = field_map
    return bool(_STRONG_INCIDENT_RE.search(query or ""))


def _level_filter_should(
    *,
    level_field: str,
    message_field: str,
) -> list[dict[str, Any]]:
    """Match error levels across ECS and flat schemas; also message cues."""
    fields = []
    for f in (level_field, *_LEVEL_FIELD_FALLBACKS):
        if f and f not in fields:
            fields.append(f)
    should: list[dict[str, Any]] = [
        {"terms": {f: list(_ERROR_LEVEL_TERMS)}} for f in fields
    ]
    should.append(
        {
            "query_string": {
                "query": "exception OR error OR panic OR traceback OR fail* OR 404 OR \"not found\"",
                "fields": [message_field],
                "default_operator": "OR",
                "lenient": True,
            }
        }
    )
    return should


def _empty_status(
    *,
    status: str,
    query: str,
    index_pattern: str | None = None,
    error: str | None = None,
    providers: list[dict[str, Any]] | None = None,
    plan: LogQueryPlan | None = None,
) -> dict[str, Any]:
    p = plan or build_log_query_plan(query)
    return {
        "hits": [],
        "status": status,
        "index_pattern": index_pattern,
        "time_gte": p.time_gte,
        "query_terms": p.search_terms(),
        "query_plan": p.to_dict(),
        "aggregations": [],
        "error": error,
        "hit_count": 0,
        "providers": providers or [],
    }


def _extract_corr_from_hits(hits: list[dict[str, Any]]) -> list[str]:
    """Pull correlation ids from live hit metadata / _source for investigate follow-up."""
    found: list[str] = []
    seen: set[str] = set()
    for hit in hits:
        meta = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
        for key in ("trace_id", "request_id", "correlation_id"):
            val = meta.get(key)
            if val and str(val).lower() not in seen:
                seen.add(str(val).lower())
                found.append(str(val))
        src = hit.get("_source") if isinstance(hit.get("_source"), dict) else {}
        for path in _TRACE_ID_FIELDS:
            cur: Any = src
            for part in path.split("."):
                if not isinstance(cur, dict):
                    cur = None
                    break
                cur = cur.get(part)
            if cur and str(cur).lower() not in seen:
                seen.add(str(cur).lower())
                found.append(str(cur))
        if len(found) >= 5:
            break
    return found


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
        # Chatting user is authorized upstream; live OAuth uses binding.user_id.
        _ = user_id
        bindings = await self._active_log_bindings(project_id)
        plan = build_log_query_plan(query)
        user_named_service = bool(plan.services)
        if not bindings:
            return _empty_status(
                status="no_binding",
                query=query,
                plan=plan,
            )
        if not plan.wants_logs:
            return {
                "hits": [],
                "status": "skipped_metrics_only",
                "index_pattern": None,
                "time_gte": plan.time_gte,
                "query_terms": plan.search_terms(),
                "query_plan": plan.to_dict(),
                "aggregations": [],
                "error": None,
                "hit_count": 0,
                "providers": [],
                "catalog": {},
            }

        from app.work.observability.incident_memory import list_active_conclusions
        from app.work.observability.vague_policy import (
            default_service_miss_question,
            merge_plan_terms,
            narrow_plan_to_service,
            prepare_log_plan,
            project_digest_terms,
            rank_digest_hits,
            resolve_narrow_target,
            top_service_from_aggregations,
        )

        # Single gate: vague / defaults / clarify / discovery / prefer_aggregations.
        plan, defaults_trace = prepare_log_plan(plan, bindings, query=query)
        vague = bool(defaults_trace.get("vague"))
        held_default_service = (
            str(defaults_trace["default_service"])
            if defaults_trace.get("discover_service")
            and defaults_trace.get("default_service")
            else None
        )

        from app.work.observability.alert_warm import get_active_incident

        active_incident = None
        for b in bindings:
            active_incident = get_active_incident(
                getattr(b, "external_meta_json", None)
            )
            if active_incident:
                break

        conclusions = await list_active_conclusions(
            self._session,
            project_id,
            service=plan.services[0] if plan.services else None,
        )
        cached_all: list[dict[str, Any]] = []
        for b in bindings:
            cached_all.extend(
                await self._cache_hits(
                    project_id, provider=b.provider, source="memory"
                )
            )
        cached_all = rank_digest_hits(cached_all, plan)
        from app.work.recall.log_events import is_hollow_placeholder_hit

        # Drop hollow ``log event`` cache rows before memory-first / clarify so
        # ≥3 placeholders cannot skip Splunk/ES live.
        cached_all = [h for h in cached_all if not is_hollow_placeholder_hit(h)]
        if vague and cached_all:
            plan = merge_plan_terms(plan, project_digest_terms(cached_all))
        defer_live = prefer_memory(
            plan,
            conclusions=conclusions,
            digest_hits=cached_all,
            query=query,
            active_incident=active_incident,
        )

        time_gte = plan.time_gte
        terms = plan.search_terms()
        provider_traces: list[dict[str, Any]] = []
        merged: list[dict[str, Any]] = []
        aggregations: list[dict[str, Any]] = []
        index_names: list[str] = []
        errors: list[str] = []
        catalog_trace: dict[str, Any] = {
            "conclusions": len(conclusions),
            "deferred_live": defer_live,
            "policy": "prefer_memory" if defer_live else "live",
            "saved_search_used": None,
            "service_index_override": None,
            "vague": vague,
            "binding_defaults": defaults_trace,
            "code_path_hints": list(defaults_trace.get("default_paths") or []),
            "needs_clarify": bool(defaults_trace.get("needs_clarify")),
            "clarify_blocks_live": bool(defaults_trace.get("clarify_blocks_live")),
            "clarifying_question": defaults_trace.get("clarifying_question"),
            "now_freshness": bool(defaults_trace.get("now_freshness")),
            "default_service_discovery": held_default_service,
            "active_incident": active_incident,
        }

        # Hard clarify: vague + no defaults → do not live fan-out.
        # Return ranked digests (if any) so the pack still has pattern context.
        if defaults_trace.get("clarify_blocks_live"):
            from app.work.observability.graph_neighbors import load_obs_neighbors

            neighbors = await load_obs_neighbors(
                self._session, project_id, cached_all[:12]
            )
            catalog_trace["status"] = "needs_clarify"
            catalog_trace["policy"] = "clarify"
            catalog_trace["obs_neighbors"] = neighbors
            return {
                "hits": cached_all[:_MAX_HITS],
                "status": "needs_clarify",
                "index_pattern": bindings[0].external_resource_id if bindings else None,
                "time_gte": plan.time_gte,
                "query_terms": plan.search_terms(),
                "query_plan": plan.to_dict(),
                "aggregations": [],
                "error": None,
                "hit_count": min(len(cached_all), _MAX_HITS),
                "providers": [
                    {
                        "provider": "clarify",
                        "status": "needs_clarify",
                        "hit_count": min(len(cached_all), _MAX_HITS),
                        "conclusions": len(conclusions),
                    }
                ],
                "catalog": catalog_trace,
                "incident_conclusions": conclusions,
                "obs_neighbors": neighbors,
                "clarifying_question": defaults_trace.get("clarifying_question"),
            }

        if defer_live and cached_all:
            from app.work.observability.graph_neighbors import load_obs_neighbors

            mem = memory_status()
            neighbors = await load_obs_neighbors(
                self._session, project_id, cached_all[:12]
            )
            catalog_trace["status"] = "memory_first"
            catalog_trace["obs_neighbors"] = neighbors
            return {
                "hits": cached_all[:_MAX_HITS],
                "status": mem,
                "index_pattern": bindings[0].external_resource_id if bindings else None,
                "time_gte": plan.time_gte,
                "query_terms": plan.search_terms(),
                "query_plan": plan.to_dict(),
                "aggregations": [],
                "error": None,
                "hit_count": min(len(cached_all), _MAX_HITS),
                "providers": [
                    {
                        "provider": "memory",
                        "status": mem,
                        "hit_count": min(len(cached_all), _MAX_HITS),
                        "conclusions": len(conclusions),
                    }
                ],
                "catalog": catalog_trace,
                "incident_conclusions": conclusions,
                "obs_neighbors": neighbors,
            }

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
                        query=query,
                        plan=plan,
                        warm_cache=warm_cache,
                    )
                else:
                    result = await self._resolve_splunk(
                        binding,
                        query=query,
                        plan=plan,
                        warm_cache=warm_cache,
                    )
            except Exception as exc:
                logger.warning(
                    "event_resolver.provider_failed",
                    provider=provider,
                    project_id=str(project_id),
                    error=str(exc),
                )
                cached = rank_digest_hits(
                    await self._cache_hits(project_id, provider=provider),
                    plan,
                )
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
            cat = result.get("catalog") or {}
            if cat.get("saved_search_used"):
                catalog_trace["saved_search_used"] = cat.get("saved_search_used")
            if cat.get("saved_search_skipped"):
                catalog_trace["saved_search_skipped"] = cat.get("saved_search_skipped")
            if cat.get("service_index_override"):
                catalog_trace["service_index_override"] = cat.get("service_index_override")
            if cat.get("code_path_hints"):
                prev = list(catalog_trace.get("code_path_hints") or [])
                for hint in cat["code_path_hints"]:
                    if hint not in prev:
                        prev.append(hint)
                catalog_trace["code_path_hints"] = prev
            if cat.get("service_map") and not catalog_trace.get("service_map"):
                catalog_trace["service_map"] = cat.get("service_map")
            if cat.get("field_map_warnings"):
                prev_w = list(catalog_trace.get("field_map_warnings") or [])
                for w in cat["field_map_warnings"]:
                    if w not in prev_w:
                        prev_w.append(w)
                catalog_trace["field_map_warnings"] = prev_w
            if cat.get("field_map_resolved") and not catalog_trace.get("field_map_resolved"):
                catalog_trace["field_map_resolved"] = cat.get("field_map_resolved")
            provider_traces.append(
                {
                    "provider": provider,
                    "status": status,
                    "hit_count": len(hits),
                    "index": cat.get("index_used") or index_pattern,
                    "error": result.get("error"),
                    "mode": plan.mode,
                    "catalog": cat,
                }
            )
            if result.get("aggregations"):
                aggregations.extend(result["aggregations"])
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

        # Narrow to dominant agg (or held default) when user didn't name a service.
        if any_live and not user_named_service and aggregations:
            top_svc = top_service_from_aggregations(aggregations)
            target_svc, narrow_extra = resolve_narrow_target(
                top_svc=top_svc, held_default=held_default_service
            )
            catalog_trace.update(narrow_extra)
            current_svcs = {s.lower() for s in plan.services}
            if target_svc and target_svc.lower() not in current_svcs:
                catalog_trace["narrowed_service"] = target_svc
                narrow = narrow_plan_to_service(plan, target_svc)
                narrowed: list[dict[str, Any]] = []
                for binding in bindings:
                    try:
                        if binding.provider == WorkProvider.ELASTICSEARCH.value:
                            nr = await self._resolve_elasticsearch(
                                binding,
                                query=query,
                                plan=narrow,
                                warm_cache=False,
                            )
                        else:
                            nr = await self._resolve_splunk(
                                binding,
                                query=query,
                                plan=narrow,
                                warm_cache=False,
                            )
                    except Exception as exc:
                        logger.warning(
                            "event_resolver.narrow_pass_failed",
                            provider=binding.provider,
                            error=str(exc),
                        )
                        continue
                    if nr.get("status") == "ok" and nr.get("hits"):
                        narrowed.extend(nr["hits"])
                        if nr.get("aggregations"):
                            aggregations.extend(nr["aggregations"])
                if narrowed:
                    merged = narrowed
                    plan = narrow
                    time_gte = plan.time_gte
                    terms = plan.search_terms()
                    catalog_trace["policy"] = "live_narrowed"

        # Discovery found nothing → same clarify exit shape as no-default vague.
        if (
            held_default_service
            and not any_live
            and not merged
            and not defaults_trace.get("clarify_blocks_live")
        ):
            from app.work.observability.graph_neighbors import load_obs_neighbors

            q = default_service_miss_question(held_default_service)
            catalog_trace["needs_clarify"] = True
            catalog_trace["default_service_miss"] = held_default_service
            catalog_trace["status"] = "needs_clarify"
            catalog_trace["policy"] = "clarify"
            catalog_trace["clarifying_question"] = q
            neighbors = await load_obs_neighbors(
                self._session, project_id, cached_all[:12]
            )
            return {
                "hits": cached_all[:_MAX_HITS],
                "status": "needs_clarify",
                "index_pattern": ", ".join(index_names) if index_names else None,
                "time_gte": plan.time_gte,
                "query_terms": plan.search_terms(),
                "query_plan": plan.to_dict(),
                "aggregations": aggregations[:20],
                "error": None,
                "hit_count": min(len(cached_all), _MAX_HITS),
                "providers": provider_traces,
                "catalog": catalog_trace,
                "incident_conclusions": conclusions,
                "obs_neighbors": neighbors,
                "clarifying_question": q,
            }

        # Digests from cache: hottest first; live hits by score — then HTTP-method boost.
        from app.work.observability.error_digest import (
            digests_cover_plan,
            rank_hits_for_plan,
        )
        from app.work.recall.log_events import is_usable_log_hit

        if any_cache and not any_live:
            merged = rank_digest_hits(merged, plan)
        else:
            merged.sort(key=_hit_sort_key)
            merged = rank_hits_for_plan(merged, plan)
        # Quality gate: hollow stale_cache placeholders never occupy the budget.
        merged = [h for h in merged if is_usable_log_hit(h)]
        # Method-shaped asks: drop stale rows that do not cover the planned verb.
        if getattr(plan, "http_methods", None):
            kept: list[dict[str, Any]] = []
            for h in merged:
                src = str(h.get("source") or "")
                stale = bool(h.get("stale_cache")) or src == "stale_cache"
                if stale and not digests_cover_plan([h], plan):
                    continue
                kept.append(h)
            merged = kept
        # Prefer live/memory over stale when both present after quality filter.
        if any(str(h.get("source") or "") in {"live", "memory"} for h in merged):
            live_mem = [
                h
                for h in merged
                if str(h.get("source") or "") in {"live", "memory"}
                and not h.get("stale_cache")
            ]
            if live_mem:
                stale_only = [
                    h
                    for h in merged
                    if h.get("stale_cache") or str(h.get("source") or "") == "stale_cache"
                ]
                # Keep non-covering gap-fill from stale only when live lacks method cover.
                if getattr(plan, "http_methods", None) and not digests_cover_plan(
                    live_mem, plan
                ):
                    merged = live_mem + [
                        h for h in stale_only if digests_cover_plan([h], plan)
                    ]
                else:
                    merged = live_mem
        merged = merged[:_MAX_HITS]
        index_label = ", ".join(index_names) if index_names else None
        catalog_trace["usable_hit_count"] = len(merged)

        if merged:
            from app.work.observability.graph_neighbors import load_obs_neighbors

            overall = "stale_cache" if (any_cache and not any_live) else "ok"
            neighbors = await load_obs_neighbors(
                self._session, project_id, merged[:12]
            )
            catalog_trace["obs_neighbors"] = neighbors
            corr = list(plan.correlation_ids or [])
            if not corr:
                for h in merged[:10]:
                    meta = h.get("metadata") if isinstance(h.get("metadata"), dict) else {}
                    for key in ("trace_id", "request_id"):
                        val = meta.get(key)
                        if val and str(val) not in corr:
                            corr.append(str(val))
            catalog_trace["correlation"] = {
                "ids": corr[:8],
                "present": bool(corr),
                "mode": plan.mode,
            }
            from app.work.observability.trace_timeline import build_trace_timeline

            timeline = build_trace_timeline(merged, correlation_ids=corr[:8])
            catalog_trace["trace_timeline"] = timeline
            return {
                "hits": merged,
                "status": overall,
                "index_pattern": index_label,
                "time_gte": time_gte,
                "query_terms": terms,
                "query_plan": plan.to_dict(),
                "aggregations": aggregations[:20],
                "error": "; ".join(errors) if errors and overall == "stale_cache" else None,
                "hit_count": len(merged),
                "catalog": catalog_trace,
                "incident_conclusions": conclusions,
                "providers": provider_traces,
                "obs_neighbors": neighbors,
                "trace_timeline": timeline,
            }

        if any_failed and not any_empty:
            return _empty_status(
                status="live_failed",
                query=query,
                index_pattern=index_label,
                error="; ".join(errors) if errors else None,
                providers=provider_traces,
                plan=plan,
            )
        if any_empty or not any_failed:
            return {
                "hits": [],
                "status": "empty_search",
                "index_pattern": index_label,
                "time_gte": time_gte,
                "query_terms": terms,
                "query_plan": plan.to_dict(),
                "aggregations": aggregations[:20],
                "error": None,
                "hit_count": 0,
                "providers": provider_traces,
                "catalog": catalog_trace,
                "incident_conclusions": conclusions,
            }
        return _empty_status(
            status="live_failed",
            query=query,
            index_pattern=index_label,
            error="; ".join(errors) if errors else None,
            providers=provider_traces,
            plan=plan,
        )

    async def _resolve_elasticsearch(
        self,
        binding: Any,
        *,
        query: str,
        plan: LogQueryPlan,
        warm_cache: bool,
    ) -> dict[str, Any]:
        from app.work.observability.catalog_routing import (
            find_matching_saved_search,
            resolve_code_paths_for_service,
            resolve_index_for_service,
        )

        from app.work.observability.field_resolve import resolve_field_map

        meta = dict(binding.external_meta_json or {})
        field_map = {**DEFAULT_FIELD_MAP, **(meta.get("field_map") or {})}
        field_map.pop("min_level", None)
        if meta.get("min_level"):
            field_map["min_level"] = meta["min_level"]
        kibana_url = meta.get("kibana_url") or meta.get("site_url")
        index_pattern = binding.external_resource_id
        catalog_meta = meta.get("observability_catalog") or {}
        field_map, field_warnings = resolve_field_map(
            field_map,
            catalog_meta.get("fields"),
            field_meta=catalog_meta.get("field_meta"),
        )
        override, svc_entry = resolve_index_for_service(binding, plan.services)
        if override:
            index_pattern = override
        saved = find_matching_saved_search(
            catalog_meta,
            services=plan.services,
            terms=plan.terms,
        )
        code_hints = resolve_code_paths_for_service(binding, plan.services)
        catalog_info: dict[str, Any] = {
            "index_used": index_pattern,
            "service_index_override": override,
            "service_map_entry": svc_entry,
            "saved_search_used": (saved or {}).get("id") or (saved or {}).get("title"),
            "code_path_hints": code_hints,
            "service_map": meta.get("service_map") or {},
            "field_map_warnings": field_warnings,
            "field_map_resolved": {
                k: field_map.get(k)
                for k in (
                    "service_field",
                    "message_field",
                    "status_field",
                    "route_field",
                    "exception_field",
                )
            },
        }

        # Live search uses the binder's OAuth (same as sync), not the chatting user.
        cred_user_id = binding.user_id
        try:
            hits, aggs = await self._live_search_es(
                user_id=cred_user_id,
                index_pattern=index_pattern,
                field_map=field_map,
                query=query,
                plan=plan,
                saved_search=saved,
            )
        except Exception as exc:
            cached = await self._cache_hits(
                binding.project_id, provider=WorkProvider.ELASTICSEARCH.value
            )
            if cached:
                return {
                    "hits": cached,
                    "status": "stale_cache",
                    "error": str(exc),
                    "catalog": catalog_info,
                }
            return {
                "hits": [],
                "status": "live_failed",
                "error": str(exc),
                "catalog": catalog_info,
            }

        # Investigate follow-up: if no explicit correlation but hits have ids, re-query.
        if plan.mode == "investigate" and hits and not plan.correlation_ids:
            corr = _extract_corr_from_hits(hits)
            if corr:
                follow = LogQueryPlan(
                    time_gte=plan.time_gte,
                    time_lte=plan.time_lte,
                    services=plan.services,
                    levels=[],
                    status_codes=[],
                    terms=plan.terms,
                    correlation_ids=corr[:3],
                    mode="investigate",
                    prefer_aggregations=False,
                    time_pin=plan.time_pin,
                    wants_metrics=plan.wants_metrics,
                    wants_logs=True,
                )
                try:
                    correlated, _ = await self._live_search_es(
                        user_id=cred_user_id,
                        index_pattern=index_pattern,
                        field_map=field_map,
                        query=query,
                        plan=follow,
                    )
                    if correlated:
                        hits = correlated
                except Exception as exc:
                    logger.warning("event_resolver.es_correlate_failed", error=str(exc))

        if not hits:
            return {
                "hits": [],
                "status": "empty_search",
                "error": None,
                "aggregations": aggs,
                "catalog": catalog_info,
            }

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

        return {
            "hits": assembler_hits,
            "status": "ok",
            "error": None,
            "aggregations": aggs,
            "catalog": catalog_info,
        }

    async def _resolve_splunk(
        self,
        binding: Any,
        *,
        query: str,
        plan: LogQueryPlan,
        warm_cache: bool,
    ) -> dict[str, Any]:
        from app.work.observability.catalog_routing import (
            find_matching_saved_search,
            resolve_code_paths_for_service,
            resolve_index_for_service,
        )
        from app.work.observability.query_guard import validate_splunk_spl

        from app.work.observability.field_resolve import resolve_field_map

        meta = dict(binding.external_meta_json or {})
        field_map = {**SPLUNK_DEFAULT_FIELD_MAP, **(meta.get("field_map") or {})}
        sourcetype = meta.get("sourcetype")
        splunk_web_url = meta.get("splunk_web_url") or meta.get("site_url")
        index_name = binding.external_resource_id
        override, svc_entry = resolve_index_for_service(binding, plan.services)
        if override:
            index_name = override
            if svc_entry and svc_entry.get("sourcetype"):
                sourcetype = svc_entry.get("sourcetype")
        catalog_meta = meta.get("observability_catalog") or {}
        field_map, field_warnings = resolve_field_map(
            field_map,
            catalog_meta.get("fields"),
            field_meta=catalog_meta.get("field_meta"),
        )
        saved = find_matching_saved_search(
            catalog_meta, services=plan.services, terms=plan.terms
        )
        code_hints = resolve_code_paths_for_service(binding, plan.services)
        catalog_info: dict[str, Any] = {
            "index_used": index_name,
            "service_index_override": override,
            "service_map_entry": svc_entry,
            "saved_search_used": (saved or {}).get("id") or (saved or {}).get("title"),
            "code_path_hints": code_hints,
            "service_map": meta.get("service_map") or {},
            "field_map_warnings": field_warnings,
            "field_map_resolved": {
                k: field_map.get(k)
                for k in (
                    "service_field",
                    "message_field",
                    "status_field",
                    "route_field",
                    "exception_field",
                )
            },
        }
        from app.work.observability.splunk_template import (
            annotate_saved_search,
            term_seed_from_saved_search,
        )

        earliest = to_splunk_earliest(plan.time_gte)
        terms = plan.search_terms()
        if saved:
            saved = annotate_saved_search(saved)
            seed, skip_reason = term_seed_from_saved_search(saved)
            if seed:
                if plan.http_methods:
                    must = " OR ".join(m.upper() for m in plan.http_methods)
                    terms = f"({must}) AND ({seed})"
                else:
                    terms = seed
            else:
                catalog_info["saved_search_skipped"] = skip_reason
                catalog_info["saved_search_used"] = None
        field_filters: dict[str, str] = {}
        service_field = field_map.get("service_field") or "sourcetype"
        if plan.services:
            field_filters[service_field] = plan.services[0]
        for cid in plan.correlation_ids[:2]:
            # Prefer explicit request/trace fields when present in field_map.
            key = field_map.get("trace_field") or field_map.get("request_id_field") or "request_id"
            field_filters[key] = cid
            break

        hit_size = _MAX_HITS if plan.mode == "investigate" else _EXEMPLAR_HITS
        # Guardrail preview of the oneshot SPL the adapter will build.
        preview_spl = (
            f'search index="{index_name}" ({terms}) earliest={earliest} latest=now | head {hit_size}'
        )
        validate_splunk_spl(preview_spl, require_earliest=True)

        # Live search uses the binder's OAuth (same as sync), not the chatting user.
        cred_user_id = binding.user_id
        try:
            rows = await self._splunk.search(
                cred_user_id,
                index=index_name,
                terms=terms,
                earliest=earliest,
                sourcetype=sourcetype,
                field_filters=field_filters or None,
                size=hit_size,
            )
            # Investigate: second pass on correlation ids discovered in results.
            if plan.mode == "investigate" and rows and not plan.correlation_ids:
                ids = []
                for row in rows[:10]:
                    for key in ("trace_id", "request_id", "trace.id", "req_id", "customer_id"):
                        val = row.get(key)
                        if val and str(val) not in ids:
                            ids.append(str(val))
                if ids:
                    corr_rows = await self._splunk.search(
                        cred_user_id,
                        index=index_name,
                        terms=ids[0],
                        earliest=earliest,
                        sourcetype=sourcetype,
                        field_filters={
                            field_map.get("trace_field")
                            or field_map.get("request_id_field")
                            or "request_id": ids[0]
                        },
                        size=_MAX_HITS,
                    )
                    if corr_rows:
                        rows = corr_rows
        except Exception as exc:
            cached = await self._cache_hits(
                binding.project_id, provider=WorkProvider.SPLUNK.value
            )
            if cached:
                return {
                    "hits": cached,
                    "status": "stale_cache",
                    "error": str(exc),
                    "catalog": catalog_info,
                }
            return {
                "hits": [],
                "status": "live_failed",
                "error": str(exc),
                "catalog": catalog_info,
            }

        if not rows:
            return {
                "hits": [],
                "status": "empty_search",
                "error": None,
                "catalog": catalog_info,
            }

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

        return {
            "hits": assembler_hits,
            "status": "ok",
            "error": None,
            "catalog": catalog_info,
        }

    async def _live_search_es(
        self,
        *,
        user_id: UUID,
        index_pattern: str,
        field_map: dict[str, Any],
        query: str,
        plan: LogQueryPlan,
        saved_search: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from app.work.observability.query_guard import validate_es_dsl

        ts_field = field_map.get("timestamp_field") or "@timestamp"
        message_field = field_map.get("message_field") or "message"
        level_field = field_map.get("level_field") or "log.level"
        stack_field = field_map.get("stack_field") or "error.stack_trace"
        service_field = field_map.get("service_field") or "service.name"
        exception_field = field_map.get("exception_field") or "error.type"
        status_field = (
            field_map.get("status_field")
            or field_map.get("status_code_field")
            or "http.response.status_code"
        )
        route_field = (
            field_map.get("route_field")
            or field_map.get("path_field")
            or "url.path"
        )
        gte = plan.time_gte
        # Prefer terms from saved search template when available.
        terms = plan.search_terms()
        if saved_search and saved_search.get("search"):
            raw_saved = str(saved_search["search"])
            seed = None
            # Kibana searchSourceJSON is not Query DSL — extract query string if present.
            if '"query"' in raw_saved and "query_string" not in raw_saved:
                import re as _re

                m = _re.search(r'"query"\s*:\s*"([^"]+)"', raw_saved)
                if m:
                    seed = m.group(1)
            elif not raw_saved.strip().startswith("{"):
                seed = raw_saved[:500]
            if seed:
                if plan.http_methods:
                    must = " OR ".join(m.upper() for m in plan.http_methods)
                    terms = f"({must}) AND ({seed})"
                else:
                    terms = seed
        filters: list[dict[str, Any]] = [
            {"range": {ts_field: {"gte": gte, "lte": plan.time_lte or "now"}}},
        ]
        must: list[dict[str, Any]] = []
        should: list[dict[str, Any]] = []

        if plan.services:
            filters.append({"terms": {service_field: plan.services}})
        if plan.status_codes:
            status_fields = [status_field, *[f for f in _STATUS_FIELDS if f != status_field]]
            status_should = [
                {"term": {f: code}} for code in plan.status_codes for f in status_fields
            ]
            filters.append(
                {"bool": {"should": status_should, "minimum_should_match": 1}}
            )
        if plan.correlation_ids:
            corr_should: list[dict[str, Any]] = []
            for cid in plan.correlation_ids:
                for f in _TRACE_ID_FIELDS:
                    corr_should.append({"term": {f: cid}})
                corr_should.append(
                    {
                        "multi_match": {
                            "query": cid,
                            "fields": [message_field, *_TRACE_ID_FIELDS],
                            "type": "best_fields",
                        }
                    }
                )
            filters.append(
                {"bool": {"should": corr_should, "minimum_should_match": 1}}
            )

        must.append(
            {
                "query_string": {
                    "query": terms,
                    "fields": [message_field, stack_field, exception_field, service_field],
                    "default_operator": "OR",
                    "lenient": True,
                }
            }
        )
        # Soft failures stay visible unless this is a strong-incident ask.
        if _should_apply_level_filter(query, field_map) and plan.mode != "investigate":
            filters.append(
                {
                    "bool": {
                        "should": _level_filter_should(
                            level_field=level_field,
                            message_field=message_field,
                        ),
                        "minimum_should_match": 1,
                    }
                }
            )

        hit_size = _MAX_HITS if plan.mode == "investigate" else _EXEMPLAR_HITS
        dsl: dict[str, Any] = {
            "size": hit_size,
            "sort": [{ts_field: "desc"}, {"_doc": "asc"}],
            "query": {
                "bool": {
                    "filter": filters,
                    "must": must,
                    **({"should": should, "minimum_should_match": 1} if should else {}),
                }
            },
            "_source": [
                ts_field,
                message_field,
                level_field,
                "level",
                "log.level",
                service_field,
                stack_field,
                exception_field,
                status_field,
                route_field,
                "trace.id",
                "traceId",
                "request_id",
                "transaction.id",
                "http.response.status_code",
                "status_code",
                "url.path",
                "http.request.method",
            ],
        }
        if plan.prefer_aggregations or plan.mode != "investigate":
            # Field-map portable aggs (non-ECS indexes set status_field / route_field).
            dsl["aggs"] = {
                "by_service": {"terms": {"field": service_field, "size": 8}},
                "by_status": {"terms": {"field": status_field, "size": 8}},
                "by_exception": {"terms": {"field": exception_field, "size": 8}},
                "by_route": {"terms": {"field": route_field, "size": 8}},
            }

        validate_es_dsl(dsl, require_time_filter=True)

        # Prefer aggs + exemplars unless investigating.
        if plan.prefer_aggregations or plan.mode != "investigate":
            raw = await self._es.search_raw(
                user_id,
                index_pattern=index_pattern,
                query_dsl=dsl,
                size=hit_size,
            )
            hits = [h for h in ((raw.get("hits") or {}).get("hits") or []) if isinstance(h, dict)]
            aggs_out = _flatten_es_aggs(raw.get("aggregations") or {})
            return hits, aggs_out

        hits = await self._es.search(
            user_id,
            index_pattern=index_pattern,
            query_dsl=dsl,
            size=hit_size,
        )
        return hits, []

    async def _cache_hits(
        self,
        project_id: UUID,
        *,
        provider: str,
        source: str = "stale_cache",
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
                entity, score=max(0.4, 0.75 - i * 0.02), source=source
            )
            label = (
                "Elasticsearch"
                if provider == WorkProvider.ELASTICSEARCH.value
                else "Splunk"
            )
            if source == "memory":
                hit["summary"] = (
                    f"[digest memory — {label}] {entity.title or entity.external_id}"
                )
            else:
                hit["summary"] = (
                    f"[stale cache — {label} unreachable] "
                    f"{entity.title or entity.external_id}"
                )
                hit["stale_cache"] = True
            hits.append(hit)
        if hits:
            logger.info(
                "event_resolver.cache_fallback",
                project_id=str(project_id),
                provider=provider,
                source=source,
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


def _flatten_es_aggs(aggs: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(aggs, dict):
        return out
    for name, body in aggs.items():
        buckets = body.get("buckets") if isinstance(body, dict) else None
        if not isinstance(buckets, list):
            continue
        for b in buckets[:8]:
            if not isinstance(b, dict):
                continue
            out.append(
                {
                    "name": name,
                    "key": b.get("key"),
                    "count": b.get("doc_count"),
                }
            )
    return out
