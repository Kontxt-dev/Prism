"""Structured log/metrics query plan for EventResolver and intent routing."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

LogMode = Literal["search", "investigate"]

_LAST_HOUR_RE = re.compile(r"\b(last\s+hour|past\s+hour|1h)\b", re.I)
_YESTERDAY_RE = re.compile(r"\byesterday\b", re.I)
_RECENTLY_RE = re.compile(r"\b(recently|recent)\b", re.I)
_LAST_N_MIN_RE = re.compile(
    r"\b(?:last|past)\s+(\d+)\s+(?:minutes?|mins?|m)\b", re.I
)
_LAST_N_HOURS_RE = re.compile(r"\b(?:last|past)\s+(\d+)\s+hours?\b", re.I)
_LAST_N_DAYS_RE = re.compile(r"\b(?:last|past)\s+(\d+)\s+days?\b", re.I)
_N_MIN_RE = re.compile(r"\b(\d+)\s*(?:minutes?|mins?|m)\b", re.I)
_AT_TIME_RE = re.compile(
    r"\bat\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\b", re.I
)
_SERVICE_RE = re.compile(
    r"\b(?:from|in|for|on)\s+(?:the\s+)?([a-z][a-z0-9_-]{1,40})\s+service\b",
    re.I,
)
_SERVICE_BARE_RE = re.compile(
    r"\b([a-z][a-z0-9_-]{1,40})\s+service\b",
    re.I,
)
_STATUS_RE = re.compile(r"\b([1-5]\d{2})\b")
_CORR_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)
_CORR_HEX_RE = re.compile(r"\b(?:trace[_-]?id|request[_-]?id|req[_-]?id)[=:\s]+([A-Za-z0-9-]{8,128})\b", re.I)
_CORR_BARE_RE = re.compile(r"\b(?:trace|request)[_-]?id\b", re.I)
_CUSTOMER_RE = re.compile(
    r"\b(?:customer|user|tenant)(?:\s+id)?[=:\s#]+([A-Za-z0-9_@.-]{2,64})\b",
    re.I,
)
_INVESTIGATE_RE = re.compile(
    r"\b(why|what happened|root cause|investigate|failed at|fail at)\b",
    re.I,
)
_TIMEOUT_RE = re.compile(r"\btimeouts?\b", re.I)
_METRIC_CUES = frozenset(
    {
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
        "apm",
    }
)
_METRIC_PHRASE_RE = re.compile(
    r"\b(increased|increasing|rising|spiking|spike|degraded|degradation|"
    r"higher than|slower than|hot|error\s*rate|request\s*rate|"
    r"how\s+many\s+(?:5\d\d|5xx|errors?))\b",
    re.I,
)
_QUERY_STOP = {
    "the", "a", "an", "what", "why", "how", "did", "does", "is", "are", "was",
    "were", "in", "on", "for", "from", "with", "about", "please", "show", "me",
    "logs", "log", "elasticsearch", "kibana", "splunk", "yesterday", "today",
    "last", "hour", "hours", "day", "days", "past", "recent", "recently", "can",
    "you", "tell", "able", "check", "encountered", "app", "my", "i", "am", "not",
    "to", "of", "and", "or", "when", "while", "into", "this", "that", "have",
    "has", "had", "get", "got", "every", "all", "minutes", "minute", "mins",
    "service", "application", "customer", "request", "failed", "fail", "able",
    "tried", "recently",
}

# Keep operational nouns that help search even if common.
_KEEP_TERMS = {
    "timeout", "timeouts", "error", "errors", "exception", "crash", "panic",
    "delete", "update", "fetch", "create", "payment", "checkout", "auth",
    "task", "tasks",
}


@dataclass
class LogQueryPlan:
    time_gte: str = "now-24h"
    time_lte: str = "now"
    services: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)
    status_codes: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    correlation_ids: list[str] = field(default_factory=list)
    mode: LogMode = "search"
    prefer_aggregations: bool = False
    time_pin: str | None = None  # "HH:MM" when user said "at 14:32"
    wants_metrics: bool = False
    wants_logs: bool = True
    # HTTP verbs from the ask (DELETE/PUT/…) — AND-required in provider search.
    http_methods: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)

    def terms_or(self) -> str:
        if not self.terms:
            return "error OR exception OR timeout OR panic OR traceback OR 500"
        return " OR ".join(self.terms)

    def search_terms(self) -> str:
        """Provider query: require planned HTTP methods so PUT noise cannot OR-win."""
        optional = self.terms_or()
        methods = [m.upper() for m in self.http_methods if m]
        if not methods:
            return optional
        must = " OR ".join(methods)
        # Drop bare method tokens from the optional side (already required).
        opt_parts = [
            t
            for t in (self.terms or [])
            if t.upper() not in {m.upper() for m in methods}
        ]
        optional = " OR ".join(opt_parts) if opt_parts else optional
        if optional and optional != must:
            return f"({must}) AND ({optional})"
        return must

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_time_gte(query: str) -> str:
    q = query or ""
    if _LAST_HOUR_RE.search(q):
        return "now-1h"
    m = _LAST_N_MIN_RE.search(q)
    if m:
        mins = min(int(m.group(1)), 24 * 60)
        return f"now-{mins}m"
    m = _N_MIN_RE.search(q)
    if m and re.search(r"\b(last|past|in the)\b", q, re.I):
        mins = min(int(m.group(1)), 24 * 60)
        return f"now-{mins}m"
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
    if re.search(
        r"\b(fail(?:ed|ure|ing)?|error|errors|exception|crash|timeout|logs?|"
        r"traceback|panic|5xx)\b",
        q,
        re.I,
    ):
        return "now-7d"
    return "now-24h"


def detect_wants_metrics(query: str) -> bool:
    # Single source of truth with query_intent (traffic counts, grafana cues, …).
    from app.intelligence.query_intent import wants_metrics_query

    if wants_metrics_query(query):
        return True
    words = set(re.findall(r"[a-z_0-9]+", (query or "").lower()))
    if words & _METRIC_CUES:
        return True
    if _METRIC_PHRASE_RE.search(query or "") and words & {
        "latency", "cpu", "memory", "mem", "api", "response", "load", "usage"
    }:
        return True
    return False


def build_log_query_plan(query: str) -> LogQueryPlan:
    q = query or ""
    lowered = q.lower()
    wants_metrics = detect_wants_metrics(q)
    # Pure metrics questions should not force a noisy log search.
    metric_only = wants_metrics and not re.search(
        r"\b(log|logs|error|exception|traceback|timeout|fail|failed|crash|5\d\d)\b",
        lowered,
    )

    time_gte = parse_time_gte(q)
    time_pin = None
    m_at = _AT_TIME_RE.search(q)
    if m_at:
        hh, mm = int(m_at.group(1)), int(m_at.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            time_pin = f"{hh:02d}:{mm:02d}"
            # Narrow window around the pin when no explicit range was given.
            if time_gte in {"now-24h", "now-7d"}:
                time_gte = "now-24h"

    services: list[str] = []
    for rx in (_SERVICE_RE, _SERVICE_BARE_RE):
        for m in rx.finditer(q):
            name = m.group(1).lower()
            if name not in {"the", "our", "my", "this", "that", "a"} and name not in services:
                services.append(name)

    status_codes = list(dict.fromkeys(_STATUS_RE.findall(q)))
    correlation_ids: list[str] = []
    for m in _CORR_HEX_RE.finditer(q):
        correlation_ids.append(m.group(1))
    for m in _CORR_UUID_RE.finditer(q):
        correlation_ids.append(m.group(0))
    for m in _CUSTOMER_RE.finditer(q):
        correlation_ids.append(m.group(1))
    # Dedupe preserve order
    seen: set[str] = set()
    corr_out: list[str] = []
    for c in correlation_ids:
        if c.lower() not in seen:
            seen.add(c.lower())
            corr_out.append(c)
    correlation_ids = corr_out

    investigate = bool(
        _INVESTIGATE_RE.search(q)
        or time_pin
        or correlation_ids
        or _CORR_BARE_RE.search(q)
    )
    mode: LogMode = "investigate" if investigate else "search"
    prefer_aggregations = bool(
        re.search(r"\b(every|all|show|list|top|pattern|how many)\b", lowered)
        and not investigate
    )

    tokens = re.findall(r"[A-Za-z0-9_./:-]+", q)
    terms: list[str] = []
    for t in tokens:
        t = t.rstrip(".,;:!?")
        if not t:
            continue
        low = t.lower()
        if low in _QUERY_STOP and low not in _KEEP_TERMS:
            continue
        if low in {s.lower() for s in services}:
            continue
        if low in {c.lower() for c in correlation_ids}:
            continue
        if len(low) < 4 and not any(ch.isdigit() for ch in low) and low not in _KEEP_TERMS:
            continue
        if low not in {x.lower() for x in terms}:
            terms.append(t)
        if len(terms) >= 12:
            break

    if _TIMEOUT_RE.search(q) and "timeout" not in {t.lower() for t in terms}:
        terms.insert(0, "timeout")

    if not terms and not metric_only:
        terms = ["error", "exception", "timeout"]
    # Thin debug asks — pad with incident fallbacks so live search is not under-specified.
    elif (
        not metric_only
        and len(terms) < 2
        and re.search(
            r"\b(why|fail|failed|error|exception|crash|timeout|logs?)\b",
            lowered,
        )
    ):
        for extra in ("error", "exception", "traceback", "fail*"):
            if extra.lower().rstrip("*") not in {t.lower().rstrip("*") for t in terms}:
                terms.append(extra)

    levels: list[str] = []
    if re.search(r"\b(error|errors|exception|crash|fatal|panic)\b", lowered):
        levels = ["error", "fatal", "critical"]

    from app.work.observability.error_digest import http_methods_from_query

    http_methods = http_methods_from_query(q)
    routes: list[str] = []
    for m in re.finditer(r"(?i)(/api/[A-Za-z0-9_{}/-]+)", q):
        path = m.group(1).rstrip(".,;:)")
        if path not in routes:
            routes.append(path)
        if len(routes) >= 4:
            break

    return LogQueryPlan(
        time_gte=time_gte,
        time_lte="now",
        services=services[:4],
        levels=levels,
        status_codes=status_codes[:6],
        terms=terms,
        correlation_ids=correlation_ids[:8],
        mode=mode,
        prefer_aggregations=prefer_aggregations,
        time_pin=time_pin,
        wants_metrics=wants_metrics,
        wants_logs=not metric_only,
        http_methods=http_methods[:4],
        routes=routes,
    )


def to_splunk_earliest(gte: str) -> str:
    """Map ES-style now-Xh / now-Xm to Splunk earliest."""
    raw = (gte or "now-24h").strip()
    if raw.startswith("now-"):
        return "-" + raw[4:]
    if raw.startswith("-"):
        return raw
    return "-24h"
