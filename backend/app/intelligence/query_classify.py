"""Classify search queries to weight retrieval channels."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class QueryClass(StrEnum):
    STACK_TRACE = "stack_trace"
    IDENTIFIER = "identifier"
    FEATURE = "feature"
    ARCHITECTURE = "architecture"
    CONFIG = "config"
    GENERAL = "general"
    EVENT_TEMPORAL = "event_temporal"


@dataclass(frozen=True)
class QueryClassification:
    query_class: QueryClass
    confidence: float
    # Channel weights for RRF fusion (relative importance)
    weights: dict[str, float]
    identifiers: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()


_STACK_RE = re.compile(
    r"(File \".+\"|, line \d+|Traceback \(most recent|at [\w$.]+\([\w./\\-]+:\d+\)|"
    r"\w+\.\w+:\d+|Exception:|Error:|panic:|FATAL)",
    re.IGNORECASE,
)
_PATH_RE = re.compile(
    r"(?:^|[\s\"'`(])([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|c|cpp|h|cs))"
    r"|(?:^|[\s\"'`(])((?:src|app|backend|frontend|lib|pkg)/[A-Za-z0-9_./\\-]+)",
    re.IGNORECASE,
)
_IDENT_RE = re.compile(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+|[a-z_][a-z0-9_]{2,}|[A-Z_]{3,})\b")
_CAMEL_RE = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")
_DOTTED_RE = re.compile(r"\b[A-Za-z_][\w]*\.[A-Za-z_][\w.]*\b")

_ARCH_TERMS = {
    "architecture",
    "layer",
    "module",
    "dependency",
    "dependencies",
    "overview",
    "structure",
    "god",
    "community",
    "coupling",
    "entrypoint",
}
_FEATURE_TERMS = {
    "implement",
    "add",
    "fix",
    "how",
    "where",
    "feature",
    "handle",
    "support",
    "flow",
    "login",
    "payment",
    "auth",
    "session",
}
_CONFIG_TERMS = {
    "config",
    "configuration",
    "env",
    "setting",
    "settings",
    "yaml",
    "toml",
    "json",
    "docker",
    "compose",
    "flag",
    "options",
}
# Strict log/incident cues — avoid stealing normal code questions
# (e.g. "what error handling…", "fix the timeout…").
_LOG_SOURCE_TERMS = {
    "log",
    "logs",
    "logging",
    "elasticsearch",
    "kibana",
    "splunk",
}
_INCIDENT_EVENT_TERMS = {
    "incident",
    "spike",
    "5xx",
    "traceback",
    "stacktrace",
    "panic",
    "outage",
    "error",
    "errors",
    "exception",
    "crash",
    "timeout",
    "failing",
    "failed",
    "failure",
}
_TEMPORAL_TERMS = {
    "yesterday",
    "today",
    "recently",
    "hour",
    "hours",
    "day",
    "days",
    "last",
    "recent",
    "past",
}


def _extract_paths(query: str) -> list[str]:
    found: list[str] = []
    for match in _PATH_RE.finditer(query):
        for group in match.groups():
            if group:
                found.append(group.replace("\\", "/"))
    return list(dict.fromkeys(found))


def _extract_identifiers(query: str) -> list[str]:
    dotted = _DOTTED_RE.findall(query)
    camel = _CAMEL_RE.findall(query)
    tokens = dotted + camel
    if not tokens:
        tokens = [t for t in _IDENT_RE.findall(query) if len(t) > 2]
    stop = {"the", "and", "for", "with", "from", "that", "this", "file", "line", "error"}
    return [t for t in dict.fromkeys(tokens) if t.lower() not in stop][:12]


def classify_query(query: str) -> QueryClassification:
    q = (query or "").strip()
    if not q:
        return QueryClassification(
            query_class=QueryClass.GENERAL,
            confidence=0.0,
            weights=_weights_for(QueryClass.GENERAL),
        )

    paths = _extract_paths(q)
    identifiers = _extract_identifiers(q)
    lowered = q.lower()
    words = set(re.findall(r"[a-z_0-9]+", lowered))

    if _STACK_RE.search(q) or (paths and re.search(r":\d+", q)):
        return QueryClassification(
            query_class=QueryClass.STACK_TRACE,
            confidence=0.95,
            weights=_weights_for(QueryClass.STACK_TRACE),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    # EVENT_TEMPORAL only when the user clearly asks about logs/observability
    # or a time-bounded failure — not every mention of "error" / "timeout".
    if words & _LOG_SOURCE_TERMS or (
        words & _INCIDENT_EVENT_TERMS and words & _TEMPORAL_TERMS
    ):
        return QueryClassification(
            query_class=QueryClass.EVENT_TEMPORAL,
            confidence=0.9,
            weights=_weights_for(QueryClass.EVENT_TEMPORAL),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    if paths and (
        words & _CONFIG_TERMS
        or any(p.endswith((".yaml", ".yml", ".toml", ".env", ".json")) for p in paths)
    ):
        return QueryClassification(
            query_class=QueryClass.CONFIG,
            confidence=0.85,
            weights=_weights_for(QueryClass.CONFIG),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    if words & _CONFIG_TERMS and len(words) <= 8:
        return QueryClassification(
            query_class=QueryClass.CONFIG,
            confidence=0.75,
            weights=_weights_for(QueryClass.CONFIG),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    token_count = len(re.findall(r"\S+", q))
    has_symbol_shape = bool(_DOTTED_RE.search(q) or _CAMEL_RE.search(q))
    if has_symbol_shape and token_count <= 3 and not (words & (_ARCH_TERMS | _CONFIG_TERMS)):
        return QueryClassification(
            query_class=QueryClass.IDENTIFIER,
            confidence=0.9 if _DOTTED_RE.search(q) else 0.75,
            weights=_weights_for(QueryClass.IDENTIFIER),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    if words & _ARCH_TERMS:
        return QueryClassification(
            query_class=QueryClass.ARCHITECTURE,
            confidence=0.8,
            weights=_weights_for(QueryClass.ARCHITECTURE),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    if words & _FEATURE_TERMS or token_count >= 4:
        return QueryClassification(
            query_class=QueryClass.FEATURE,
            confidence=0.7,
            weights=_weights_for(QueryClass.FEATURE),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    if (len(identifiers) <= 3 and token_count <= 4) or (
        len(identifiers) == 1 and token_count <= 2
    ):
        return QueryClassification(
            query_class=QueryClass.IDENTIFIER,
            confidence=0.7,
            weights=_weights_for(QueryClass.IDENTIFIER),
            identifiers=tuple(identifiers),
            paths=tuple(paths),
        )

    return QueryClassification(
        query_class=QueryClass.GENERAL,
        confidence=0.5,
        weights=_weights_for(QueryClass.GENERAL),
        identifiers=tuple(identifiers),
        paths=tuple(paths),
    )


def _weights_for(query_class: QueryClass) -> dict[str, float]:
    table = {
        QueryClass.EVENT_TEMPORAL: {
            "exact": 1.5,
            "exact_code": 1.0,
            "path": 1.2,
            "sparse": 1.5,
            "lexical": 1.2,
            "dense": 1.2,
            "graph": 1.8,
            "map": 0.5,
        },
        QueryClass.STACK_TRACE: {
            "exact": 1.6,
            "exact_code": 1.2,
            "path": 1.8,
            "sparse": 1.2,
            "lexical": 1.0,
            "dense": 0.5,
            "graph": 0.8,
            "map": 0.2,
        },
        QueryClass.IDENTIFIER: {
            "exact": 2.0,
            "exact_code": 1.8,
            "path": 0.8,
            "sparse": 1.0,
            "lexical": 1.4,
            "dense": 0.6,
            "graph": 0.9,
            "map": 0.3,
        },
        QueryClass.FEATURE: {
            "exact": 0.7,
            "exact_code": 0.9,
            "path": 0.6,
            "sparse": 1.3,
            "lexical": 1.0,
            "dense": 1.5,
            "graph": 1.0,
            "map": 1.2,
        },
        QueryClass.ARCHITECTURE: {
            "exact": 0.9,
            "exact_code": 1.0,
            "path": 0.9,
            "sparse": 1.3,
            "lexical": 1.1,
            "dense": 1.3,
            "graph": 1.4,
            "map": 1.2,
        },
        QueryClass.CONFIG: {
            "exact": 1.0,
            "exact_code": 1.1,
            "path": 1.8,
            "sparse": 1.2,
            "lexical": 0.8,
            "dense": 0.7,
            "graph": 0.4,
            "map": 0.2,
        },
        QueryClass.GENERAL: {
            "exact": 1.0,
            "exact_code": 1.0,
            "path": 0.8,
            "sparse": 1.2,
            "lexical": 1.0,
            "dense": 1.1,
            "graph": 0.8,
            "map": 0.6,
        },
    }
    return dict(table[query_class])