"""Observability catalog, live guardrails, evidence cards, and incident memory."""

__all__ = [
    "refresh_observability_catalog",
    "build_runtime_evidence_section",
    "enrich_log_event_card",
    "freeze_log_event_card",
    "slim_log_hits",
    "redact_text",
    "validate_es_dsl",
    "validate_splunk_spl",
    "prefer_live",
    "prefer_memory",
]


def __getattr__(name: str):
    if name == "refresh_observability_catalog":
        from app.work.observability.catalog import refresh_observability_catalog

        return refresh_observability_catalog
    if name in {
        "build_runtime_evidence_section",
        "enrich_log_event_card",
        "freeze_log_event_card",
        "slim_log_hits",
        "redact_text",
    }:
        from app.work.observability import evidence as _evidence

        return getattr(_evidence, name)
    if name in {"validate_es_dsl", "validate_splunk_spl"}:
        from app.work.observability import query_guard as _guard

        return getattr(_guard, name)
    if name in {"prefer_live", "prefer_memory"}:
        from app.work.observability import live_policy as _policy

        return getattr(_policy, name)
    raise AttributeError(name)
