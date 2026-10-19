"""Structured query intent: classify-with-clarification for Prism retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Literal

from app.config import settings
from app.intelligence.query_classify import QueryClass, classify_query


class IntentGoal(StrEnum):
    DEBUG = "debug"
    LOCATE = "locate"
    IMPLEMENT = "implement"
    EXPLAIN = "explain"
    COMPARE = "compare"
    CONFIG = "config"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class QueryIntent:
    goal: IntentGoal
    needs_code: bool
    needs_logs: bool
    needs_tickets: bool
    entities: tuple[str, ...]
    time_hint: str | None
    confidence: float
    ambiguity: str | None
    clarifying_question: str | None
    action: Literal["proceed", "clarify"]
    source: Literal["heuristic", "llm", "hybrid"]
    query_class: QueryClass
    needs_metrics: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal.value,
            "needs_code": self.needs_code,
            "needs_logs": self.needs_logs,
            "needs_tickets": self.needs_tickets,
            "needs_metrics": self.needs_metrics,
            "entities": list(self.entities),
            "time_hint": self.time_hint,
            "confidence": self.confidence,
            "ambiguity": self.ambiguity,
            "clarifying_question": self.clarifying_question,
            "action": self.action,
            "source": self.source,
            "query_class": self.query_class.value,
        }


_DEBUG_CUES = {
    "why",
    "fail",
    "fails",
    "failed",
    "failing",
    "failure",
    "error",
    "errors",
    "exception",
    "crash",
    "timeout",
    "broken",
    "bug",
    "issue",
    "traceback",
    "stacktrace",
    "panic",
}
_FAILURE_PHRASES = (
    r"\bcan'?t\b",
    r"\bcannot\b",
    r"\bunable\b",
    r"\bnot able\b",
    r"\bdoesn'?t work\b",
    r"\bdon'?t work\b",
    r"\bnot working\b",
    r"\bwont work\b",
    r"\bwon'?t work\b",
    # Outcome reports: "was not deleted", "wasn't updated", "failed to create"
    r"\b(?:was\s+)?not\s+(?:deleted|updated|created|saved|removed|persisted)\b",
    r"\bwasn'?t\s+(?:deleted|updated|created|saved|removed|persisted)\b",
    r"\bfailed\s+to\s+(?:delete|update|create|save|remove)\b",
    r"\b(?:delete|update|create|save)\s+failed\b",
)
_EXPLAIN_CUES = {"how", "explain", "works", "work", "flow", "overview", "understand"}
_IMPLEMENT_CUES = {"implement", "add", "build", "create", "support", "change", "fix"}
_LOCATE_CUES = {"where", "find", "locate", "which"}
_COMPARE_CUES = {"compare", "difference", "vs", "versus", "between"}
_CONFIG_CUES = {"config", "configuration", "env", "setting", "settings", "docker", "compose"}
_LOG_TERMS = {"log", "logs", "elasticsearch", "kibana", "splunk", "trace", "tracing"}
_TICKET_TERMS = {"jira", "ticket", "issue", "notion", "sprint", "epic", "story"}
_METRIC_TERMS = {
    "latency",
    "p50",
    "p95",
    "p99",
    "cpu",
    "memory",
    "mem",
    "throughput",
    "saturation",
    "slo",
    "sla",
    "dashboard",
    "grafana",
    "prometheus",
    "promql",
    "rpm",
    "rps",
    "qps",
    "5xx",
    "4xx",
    "metrics",
    "metric",
    "otel",
    "opentelemetry",
    "apm",
    "timeseries",
    "histogram",
    "counter",
    "gauge",
}
_METRIC_PHRASE_RE = re.compile(
    r"\b("
    r"error\s*rate|request\s*rate|success\s*rate|"
    r"how\s+many\s+(?:5\d\d|5xx|errors?)|"
    r"number\s+of\s+(?:5\d\d|5xx|errors?)|"
    r"live\s+metrics?|prom(?:etheus)?\s+metrics?"
    r")\b",
    re.I,
)
# Traffic / request-volume asks (must stay narrow — not "count the handlers in code").
_TRAFFIC_COUNT_RE = re.compile(
    r"\b("
    r"(?:total\s+)?(?:count|number)\s+of\s+(?:all\s+)?(?:http\s+)?requests?"
    r"|how\s+many\s+(?:http\s+)?requests?"
    r"|requests?\s+(?:recorded|count|total|volume)"
    r"|total\s+(?:request|http)\s+count"
    r"|request\s+count"
    r"|traffic\s+(?:count|volume|total)"
    r")\b",
    re.I,
)
_HTTP_METRIC_NAME_RE = re.compile(
    r"\bhttp_[a-z0-9_]+(?:_total|_count|_sum|_bucket)?\b",
    re.I,
)
_TIME_HINTS = (
    (re.compile(r"\b(last\s+hour|past\s+hour|1h)\b", re.I), "now-1h"),
    (re.compile(r"\byesterday\b", re.I), "now-1d/d"),
    (re.compile(r"\b(?:last|past)\s+(\d+)\s+hours?\b", re.I), None),  # special
    (re.compile(r"\b(?:last|past)\s+(\d+)\s+days?\b", re.I), None),
)


def _wants_metrics(query: str, words: set[str]) -> bool:
    if words & _METRIC_TERMS:
        return True
    q = query or ""
    if _METRIC_PHRASE_RE.search(q):
        return True
    if _TRAFFIC_COUNT_RE.search(q):
        return True
    # "total count of all requests … across all handlers"
    if words & {"request", "requests"} and words & {
        "count",
        "total",
        "recorded",
        "volume",
        "throughput",
    }:
        return True
    # Handlers only when clearly about HTTP/traffic, not code "event handlers".
    if words & {"handler", "handlers"} and words & {"request", "requests", "recorded", "traffic", "http"}:
        if words & {"count", "total", "recorded", "volume", "how", "many", "across"}:
            return True
    if _HTTP_METRIC_NAME_RE.search(q):
        return True
    if re.search(r"\b(latency|cpu usage|memory usage|error rate|request rate)\b", q, re.I):
        return True
    if re.search(r"\b(grafana|prometheus|dashboard|promql)\b", q, re.I):
        return True
    # "which route/handler is slowest|highest latency"
    if re.search(r"\b(slowest|highest|worst|hottest)\b", q, re.I) and words & {
        "route",
        "routes",
        "handler",
        "handlers",
        "endpoint",
        "endpoints",
        "path",
        "latency",
        "p95",
        "p99",
        "duration",
    }:
        return True
    if re.search(
        r"\b(increase|increased|rising|spike|spiking|degraded|higher)\b", q, re.I
    ) and words & {"latency", "cpu", "memory", "mem", "api", "load", "usage", "errors", "error"}:
        return True
    return False


def wants_metrics_query(query: str) -> bool:
    """Public helper — keep log_query / chat detectors in sync."""
    return _wants_metrics(query or "", _words(query or ""))


def _words(query: str) -> set[str]:
    return set(re.findall(r"[a-z_0-9]+", (query or "").lower()))


def _has_failure_phrase(query: str) -> bool:
    q = (query or "").lower()
    return any(re.search(p, q) for p in _FAILURE_PHRASES)


def _time_hint(query: str) -> str | None:
    q = query or ""
    if re.search(r"\b(last\s+hour|past\s+hour|1h)\b", q, re.I):
        return "now-1h"
    m = re.search(r"\b(?:last|past)\s+(\d+)\s+(?:minutes?|mins?|m)\b", q, re.I)
    if m:
        return f"now-{min(int(m.group(1)), 24 * 60)}m"
    m = re.search(r"\b(?:last|past)\s+(\d+)\s+hours?\b", q, re.I)
    if m:
        return f"now-{min(int(m.group(1)), 168)}h"
    if re.search(r"\byesterday\b", q, re.I):
        return "now-1d/d"
    m = re.search(r"\b(?:last|past)\s+(\d+)\s+days?\b", q, re.I)
    if m:
        return f"now-{min(int(m.group(1)), 30)}d"
    return None


def _topic_snippet(query: str, *, limit: int = 48) -> str:
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if len(cleaned) <= limit:
        return cleaned or "this"
    return cleaned[: limit - 1].rstrip() + "…"


def _goal_ambiguity_question(topic: str) -> str:
    return (
        f"Are you debugging a runtime failure around “{_topic_snippet(topic)}” "
        f"(I can pull logs if connected), or do you want an explanation of how it is "
        f"implemented in code?"
    )


def plan_intent_heuristic(
    query: str,
    *,
    has_log_binding: bool = False,
    has_es_binding: bool | None = None,
    has_ticket_binding: bool = False,
    has_metrics_binding: bool = False,
    clarify_on_goal_ambiguity: bool | None = None,
) -> QueryIntent:
    """Deterministic intent plan (no LLM)."""
    if has_es_binding is not None:
        has_log_binding = has_log_binding or has_es_binding
    clarify_flag = (
        settings.intent_clarify_on_goal_ambiguity
        if clarify_on_goal_ambiguity is None
        else clarify_on_goal_ambiguity
    )
    classification = classify_query(query)
    qc = classification.query_class
    entities = tuple(classification.identifiers[:8])
    words = _words(query)
    lowered = (query or "").lower()
    failure_phrase = _has_failure_phrase(query)
    has_debug = bool(words & _DEBUG_CUES) or failure_phrase
    has_explain = bool(words & _EXPLAIN_CUES)
    has_implement = bool(words & _IMPLEMENT_CUES)
    has_locate = bool(words & _LOCATE_CUES)
    has_compare = bool(words & _COMPARE_CUES)
    has_config = bool(words & _CONFIG_CUES) or qc == QueryClass.CONFIG
    wants_logs_explicit = bool(words & _LOG_TERMS)
    wants_metrics = _wants_metrics(query, words)
    # Soft bias when Grafana/Prometheus is bound: debug/error asks can pull metrics
    # without requiring the user to name Grafana. Not a hard gate either way.
    if has_metrics_binding and not wants_metrics and has_debug:
        if failure_phrase or words & {"error", "errors", "timeout", "timeouts", "5xx", "latency"}:
            wants_metrics = True
    wants_tickets = bool(words & _TICKET_TERMS) or has_ticket_binding and bool(
        re.search(r"\b[A-Z][A-Z0-9]+-\d+\b", query or "")
    )
    time_hint = _time_hint(query)
    # Pure metrics questions should not fan out live log search.
    metric_only = wants_metrics and not (
        has_debug or wants_logs_explicit or failure_phrase
    )
    if metric_only:
        return QueryIntent(
            goal=IntentGoal.DEBUG,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            entities=entities,
            time_hint=time_hint,
            confidence=0.86,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
            needs_metrics=True,
        )

    # High-precision detectors
    if qc == QueryClass.STACK_TRACE:
        return QueryIntent(
            goal=IntentGoal.DEBUG,
            needs_code=True,
            needs_logs=(has_log_binding or wants_logs_explicit) and not metric_only,
            needs_tickets=bool(wants_tickets and has_ticket_binding),
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=time_hint,
            confidence=0.95,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    if qc == QueryClass.EVENT_TEMPORAL or (wants_logs_explicit and has_debug):
        return QueryIntent(
            goal=IntentGoal.DEBUG,
            needs_code=True,
            needs_logs=True if has_log_binding or wants_logs_explicit else False,
            needs_tickets=bool(wants_tickets and has_ticket_binding),
            entities=entities,
            time_hint=time_hint,
            confidence=0.92,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc if qc == QueryClass.EVENT_TEMPORAL else QueryClass.FEATURE,
            needs_metrics=wants_metrics,
        )

    if qc == QueryClass.IDENTIFIER and len(re.findall(r"\S+", query or "")) <= 4:
        return QueryIntent(
            goal=IntentGoal.LOCATE,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.9,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    # Clear debug (why + failure / not able) — fan-out logs when log provider bound; no CQ
    if has_debug and (failure_phrase or "why" in words or "what" in words and "happen" in lowered):
        return QueryIntent(
            goal=IntentGoal.DEBUG,
            needs_code=True,
            needs_logs=bool(has_log_binding),
            needs_tickets=bool(wants_tickets and has_ticket_binding),
            entities=entities,
            time_hint=time_hint,
            confidence=0.88,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
            needs_metrics=wants_metrics,
        )

    if has_compare:
        return QueryIntent(
            goal=IntentGoal.COMPARE,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.8,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    if has_config and not has_debug:
        return QueryIntent(
            goal=IntentGoal.CONFIG,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.8,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc if qc == QueryClass.CONFIG else QueryClass.CONFIG,
        )

    if has_implement and not has_debug:
        return QueryIntent(
            goal=IntentGoal.IMPLEMENT,
            needs_code=True,
            needs_logs=False,
            needs_tickets=bool(wants_tickets and has_ticket_binding),
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.82,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    if has_locate and not has_debug and not has_explain:
        return QueryIntent(
            goal=IntentGoal.LOCATE,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.8,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    # Goal ambiguity: vague "about X" / topic-only with both explain-ish and no clear debug
    vague_about = bool(
        re.search(r"\b(tell me about|what about|regarding|info on|information on)\b", lowered)
    )
    topic_only = (
        not has_debug
        and not has_implement
        and not has_locate
        and not has_compare
        and (vague_about or (has_explain and "how" not in words))
    )
    dual_goal = (
        clarify_flag
        and not has_debug
        and has_explain
        and has_implement
    )
    if clarify_flag and (topic_only or dual_goal):
        ambiguity = "goal_explain_vs_implement" if dual_goal else "goal_underspecified"
        return QueryIntent(
            goal=IntentGoal.UNKNOWN,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.45,
            ambiguity=ambiguity,
            clarifying_question=_goal_ambiguity_question(query),
            action="clarify",
            source="heuristic",
            query_class=qc,
        )

    if has_explain:
        return QueryIntent(
            goal=IntentGoal.EXPLAIN,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=None,
            confidence=0.75,
            ambiguity=None,
            clarifying_question=None,
            action="proceed",
            source="heuristic",
            query_class=qc,
        )

    # Feature/general fallback — low confidence may trigger LLM
    conf = float(classification.confidence or 0.5)
    if conf < 0.55:
        return QueryIntent(
            goal=IntentGoal.UNKNOWN,
            needs_code=True,
            needs_logs=False,
            needs_tickets=False,
            needs_metrics=wants_metrics,
            entities=entities,
            time_hint=time_hint,
            confidence=conf,
            ambiguity="low_confidence",
            clarifying_question=_goal_ambiguity_question(query) if clarify_flag else None,
            action="clarify" if clarify_flag and conf < 0.4 else "proceed",
            source="heuristic",
            query_class=qc,
        )

    return QueryIntent(
        goal=IntentGoal.EXPLAIN if qc == QueryClass.FEATURE else IntentGoal.UNKNOWN,
        needs_code=True,
        needs_logs=False,
        needs_tickets=bool(wants_tickets and has_ticket_binding),
        needs_metrics=wants_metrics,
        entities=entities,
        time_hint=time_hint,
        confidence=max(conf, 0.6),
        ambiguity=None,
        clarifying_question=None,
        action="proceed",
        source="heuristic",
        query_class=qc,
    )


def _intent_from_llm_payload(
    data: dict[str, Any],
    *,
    fallback: QueryIntent,
    has_log_binding: bool,
    has_ticket_binding: bool,
) -> QueryIntent:
    goal_raw = str(data.get("goal") or fallback.goal.value).lower()
    try:
        goal = IntentGoal(goal_raw)
    except ValueError:
        goal = fallback.goal

    action_raw = str(data.get("action") or "proceed").lower()
    action: Literal["proceed", "clarify"] = (
        "clarify" if action_raw == "clarify" else "proceed"
    )
    needs_logs = bool(data.get("needs_logs", fallback.needs_logs))
    if needs_logs and not has_log_binding and not bool(data.get("force_logs")):
        # Still allow needs_logs True so planner can try; binding absence is handled by resolver
        pass
    needs_metrics = bool(data.get("needs_metrics", fallback.needs_metrics))
    needs_tickets = bool(data.get("needs_tickets", fallback.needs_tickets)) and (
        has_ticket_binding or bool(data.get("needs_tickets"))
    )
    cq = data.get("clarifying_question")
    if action == "clarify" and not cq:
        cq = _goal_ambiguity_question(" ".join(fallback.entities) or "this")
    if action == "proceed":
        cq = None
    conf = float(data.get("confidence") or fallback.confidence)
    entities = tuple(data.get("entities") or list(fallback.entities))[:8]
    return QueryIntent(
        goal=goal,
        needs_code=bool(data.get("needs_code", True)),
        needs_logs=needs_logs,
        needs_tickets=needs_tickets,
        entities=entities if isinstance(entities, tuple) else tuple(str(e) for e in entities),
        time_hint=data.get("time_hint") or fallback.time_hint,
        confidence=conf,
        ambiguity=data.get("ambiguity") if action == "clarify" else None,
        clarifying_question=str(cq) if cq else None,
        action=action,
        source="hybrid" if fallback.source == "heuristic" else "llm",
        query_class=fallback.query_class,
        needs_metrics=needs_metrics,
    )


async def plan_intent(
    query: str,
    *,
    has_log_binding: bool = False,
    has_es_binding: bool | None = None,
    has_ticket_binding: bool = False,
    has_metrics_binding: bool = False,
    use_llm: bool | None = None,
) -> QueryIntent:
    """Plan intent with heuristics; optionally fill via cheap LLM when unsure.

    When ``intent_clarification_enabled`` is off (default), still run the full
    heuristic so ``needs_logs`` / debug routing works — only the clarify *action*
    is suppressed. Never fall back to a class-only stub that only fans out logs
    for EVENT_TEMPORAL / STACK_TRACE.
    """
    if has_es_binding is not None:
        has_log_binding = has_log_binding or has_es_binding

    clarification_on = bool(getattr(settings, "intent_clarification_enabled", False))
    heuristic = plan_intent_heuristic(
        query,
        has_log_binding=has_log_binding,
        has_ticket_binding=has_ticket_binding,
        has_metrics_binding=has_metrics_binding,
        # When the gate is off, never emit clarify from heuristics either.
        clarify_on_goal_ambiguity=False if not clarification_on else None,
    )
    if not clarification_on:
        if heuristic.action == "clarify":
            return replace(
                heuristic,
                action="proceed",
                clarifying_question=None,
                ambiguity=None,
            )
        return heuristic

    threshold = float(getattr(settings, "intent_llm_confidence_threshold", 0.65) or 0.65)
    llm_enabled = (
        settings.intent_llm_enabled if use_llm is None else use_llm
    )
    needs_llm = llm_enabled and (
        heuristic.confidence < threshold
        or heuristic.ambiguity == "low_confidence"
        or heuristic.goal == IntentGoal.UNKNOWN
        and heuristic.action == "proceed"
        and heuristic.confidence < 0.7
    )
    # Clear heuristic decisions (debug proceed, locate, etc.) skip LLM
    if heuristic.action == "proceed" and heuristic.goal != IntentGoal.UNKNOWN and heuristic.confidence >= threshold:
        needs_llm = False
    if heuristic.action == "clarify" and heuristic.confidence >= 0.4 and heuristic.clarifying_question:
        # Goal ambiguity already decided — optional LLM polish skipped for latency
        needs_llm = heuristic.confidence < 0.4

    if not needs_llm:
        return heuristic

    try:
        from app.infrastructure.llm_gateway import get_llm_gateway

        gateway = get_llm_gateway()
        payload = await gateway.classify_intent_json(
            query,
            has_log_binding=has_log_binding,
            has_ticket_binding=has_ticket_binding,
        )
        if not payload:
            return heuristic
        return _intent_from_llm_payload(
            payload,
            fallback=heuristic,
            has_log_binding=has_log_binding,
            has_ticket_binding=has_ticket_binding,
        )
    except Exception:
        return heuristic
