"""Thin event layer: alert webhook → mark active incident + warm log digests.

Does not replace live query. Keeps signature digests fresh when ops tooling
pages, so the next calm chat can memory-first on that service.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.enums import WorkProvider
from app.core.logging import get_logger

logger = get_logger(__name__)

ACTIVE_INCIDENT_HOURS = 2
_WARM_LOOKBACK = "now-2h"
_WARM_SAMPLE_SIZE = 40
_FIRING_STATES = frozenset(
    {"firing", "alerting", "alert", "open", "active", "triggered", "critical"}
)
_RESOLVED_STATES = frozenset({"ok", "resolved", "normal", "closed", "inactive"})


def extract_service_from_alert(
    *,
    labels: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    default: str | None = None,
) -> str | None:
    """Best-effort service name from alert labels / payload / entity meta."""
    for blob in (labels, metadata, payload):
        if not isinstance(blob, dict):
            continue
        for key in ("service", "service_name", "app", "application", "job"):
            val = blob.get(key)
            if val and str(val).strip():
                return str(val).strip()
        # Nested Grafana-style result / commonLabels already flattened by caller.
        result = blob.get("result")
        if isinstance(result, dict) and result.get("service"):
            return str(result["service"]).strip()
    if default and str(default).strip() and str(default).strip().lower() != "unknown":
        return str(default).strip()
    return None


def is_firing_state(state: str | None) -> bool:
    return str(state or "").strip().lower() in _FIRING_STATES


def is_resolved_state(state: str | None) -> bool:
    return str(state or "").strip().lower() in _RESOLVED_STATES


def get_active_incident(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return non-expired active_incident from binding meta, else None."""
    if not isinstance(meta, dict):
        return None
    raw = meta.get("active_incident")
    if not isinstance(raw, dict):
        return None
    expires = raw.get("expires_at")
    if not expires:
        return None
    try:
        exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    except ValueError:
        return None
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if datetime.now(UTC) >= exp:
        return None
    return raw


def set_active_incident(
    meta: dict[str, Any],
    *,
    service: str | None,
    title: str | None,
    provider: str,
) -> dict[str, Any]:
    """Stamp a short-lived active_incident on binding meta."""
    out = dict(meta or {})
    now = datetime.now(UTC)
    out["active_incident"] = {
        "service": service,
        "title": (title or "alert")[:200],
        "provider": provider,
        "state": "firing",
        "fired_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=ACTIVE_INCIDENT_HOURS)).isoformat(),
    }
    return out


def clear_active_incident(meta: dict[str, Any]) -> dict[str, Any]:
    out = dict(meta or {})
    out.pop("active_incident", None)
    return out


async def after_alert_ingested(
    session: Any,
    project_id: UUID,
    *,
    service: str | None,
    title: str | None,
    provider: str,
    state: str,
) -> dict[str, Any]:
    """Mark/clear active incident on log bindings; warm digests when firing."""
    from app.repositories.work_repository import ProjectBindingRepository

    trace: dict[str, Any] = {
        "service": service,
        "warmed": False,
        "bindings_marked": 0,
        "digest_count": 0,
        "skipped": None,
    }
    bindings_repo = ProjectBindingRepository(session)
    log_bindings = []
    for provider_name in (
        WorkProvider.ELASTICSEARCH.value,
        WorkProvider.SPLUNK.value,
    ):
        rows = await bindings_repo.get_for_project(project_id, provider=provider_name)
        log_bindings.extend([b for b in rows if b.is_active])

    if not log_bindings:
        trace["skipped"] = "no_log_binding"
        return trace

    resolved = is_resolved_state(state)
    firing = is_firing_state(state)
    if not resolved and not firing:
        trace["skipped"] = f"state:{state}"
        return trace

    for binding in log_bindings:
        base = dict(binding.external_meta_json or {})
        svc = service or base.get("default_service")
        if resolved:
            binding.external_meta_json = clear_active_incident(base)
        else:
            binding.external_meta_json = set_active_incident(
                base, service=svc, title=title, provider=provider
            )
        trace["bindings_marked"] += 1
    await session.flush()

    if resolved:
        trace["skipped"] = "resolved"
        return trace

    try:
        digest_count = await _warm_log_bindings(
            session, log_bindings, service=service
        )
        trace["warmed"] = digest_count > 0
        trace["digest_count"] = digest_count
    except Exception as exc:
        logger.warning(
            "obs.alert_warm.failed",
            project_id=str(project_id),
            error=str(exc),
        )
        trace["skipped"] = f"warm_error:{exc}"[:200]
    return trace


async def _warm_log_bindings(
    session: Any,
    bindings: list[Any],
    *,
    service: str | None,
) -> int:
    from app.repositories.oauth_connection_repository import OAuthConnectionRepository
    from app.work.adapters.elasticsearch.service import ElasticsearchService
    from app.work.adapters.elasticsearch.signatures import digests_from_raw_hits
    from app.work.adapters.splunk.service import SplunkService
    from app.work.adapters.splunk.signatures import digests_from_raw_results
    from app.work.observability.live_policy import DIGEST_STORE_CAP
    from app.work.sync_orchestrator import SyncOrchestrator

    oauth = OAuthConnectionRepository(session)
    es = ElasticsearchService(oauth)
    splunk = SplunkService(oauth)
    orchestrator = SyncOrchestrator(session)
    total = 0

    for binding in bindings:
        meta = dict(binding.external_meta_json or {})
        field_map = dict(meta.get("field_map") or {})
        if meta.get("min_level"):
            field_map["min_level"] = meta["min_level"]
        try:
            if binding.provider == WorkProvider.ELASTICSEARCH.value:
                kibana_url = meta.get("kibana_url") or meta.get("site_url")
                hits = await es.fetch_error_sample(
                    binding.user_id,
                    index_pattern=binding.external_resource_id,
                    field_map=field_map,
                    size=_WARM_SAMPLE_SIZE,
                    lookback=_WARM_LOOKBACK,
                )
                digests = digests_from_raw_hits(
                    hits,
                    field_map=field_map,
                    index_pattern=binding.external_resource_id,
                    kibana_url=kibana_url,
                    cap=DIGEST_STORE_CAP,
                )
            elif binding.provider == WorkProvider.SPLUNK.value:
                rows = await splunk.fetch_error_sample(
                    binding.user_id,
                    index=binding.external_resource_id,
                    sourcetype=meta.get("sourcetype"),
                    size=_WARM_SAMPLE_SIZE,
                )
                digests = digests_from_raw_results(
                    rows,
                    index=binding.external_resource_id,
                    field_map=field_map,
                    cap=DIGEST_STORE_CAP,
                )
            else:
                continue
        except Exception as exc:
            logger.warning(
                "obs.alert_warm.provider_failed",
                provider=binding.provider,
                error=str(exc),
            )
            continue

        if service:
            filtered = [
                d
                for d in digests
                if str((d.metadata_json or {}).get("service") or "").lower()
                == service.lower()
                or service.lower()
                in str(d.title or "").lower()
            ]
            # Keep filtered when we matched; otherwise keep all (service label may differ).
            if filtered:
                digests = filtered

        if digests:
            await orchestrator.persist_normalized_entities(
                binding, digests, reconcile_tombstones=False
            )
            total += len(digests)
            logger.info(
                "obs.alert_warm.persisted",
                provider=binding.provider,
                digests=len(digests),
                service=service,
            )
    return total
