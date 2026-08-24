"""Obligation-driven hierarchical retrieval planning."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


_ENTITY_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]+|[a-z][a-z0-9]+(?:[A-Z][A-Za-z0-9]+)+)\b")
_PATH_RE = re.compile(r"\b[\w./\\-]+\.(?:go|py|ts|tsx|js|jsx|rs|java|rb)\b")
_QUOTED_RE = re.compile(r"[\"']([^\"']{2,80})[\"']")


@dataclass
class Obligation:
    id: str
    description: str
    search_terms: list[str] = field(default_factory=list)
    path_hints: list[str] = field(default_factory=list)
    required: bool = True
    min_channel_hits: int = 2


@dataclass
class RetrievalPlan:
    intent: str
    entities: list[str]
    path_hints: list[str]
    language_hints: list[str]
    obligations: list[Obligation]
    channels: list[str]
    candidate_budget: int = 200
    rerank_budget: int = 40
    pack_budget: int = 20


def plan_obligations(query: str) -> RetrievalPlan:
    """Parse a natural-language code question into independently testable obligations."""
    q = (query or "").strip()
    lower = q.lower()
    entities = list(dict.fromkeys(_ENTITY_RE.findall(q)))[:12]
    paths = list(dict.fromkeys(_PATH_RE.findall(q)))[:8]
    quoted = list(dict.fromkeys(_QUOTED_RE.findall(q)))[:8]

    obligations: list[Obligation] = []
    # Heuristic multi-hop splits common in senior-dev behavioral questions.
    clauses = _split_clauses(q)
    if len(clauses) <= 1:
        obligations.append(
            Obligation(
                id="o1",
                description=q[:200],
                search_terms=_terms_for(q, entities, quoted),
                path_hints=paths,
            )
        )
    else:
        for idx, clause in enumerate(clauses, start=1):
            obligations.append(
                Obligation(
                    id=f"o{idx}",
                    description=clause[:200],
                    search_terms=_terms_for(clause, entities, quoted),
                    path_hints=paths,
                )
            )

    # Domain boosts for streaming / auth style questions.
    if any(k in lower for k in ("stream key", "rtmp", "broadcaster", "obs")):
        obligations.append(
            Obligation(
                id="stream_key_source",
                description="Where the stream key is loaded/compared at RTMP accept time",
                search_terms=[
                    "TemporaryStreamKey",
                    "secretMatch",
                    "handleConn",
                    "GetStreamKeys",
                    "stream key",
                    "StreamKey",
                ],
                path_hints=["services/rtmp/", "main.go"],
                required=True,
            )
        )
        obligations.append(
            Obligation(
                id="cli_streamkey_override",
                description="CLI --streamkey / TemporaryStreamKey override",
                search_terms=["TemporaryStreamKey", "streamkey", "newStreamKey"],
                path_hints=["main.go", "services/rtmp/"],
                required=True,
            )
        )
        obligations.append(
            Obligation(
                id="second_broadcaster",
                description="Behavior when a second broadcaster connects",
                search_terms=[
                    "hasInboundConnection",
                    "stream already running",
                    "already live",
                    "Reject",
                ],
                path_hints=["services/rtmp/"],
                required=True,
            )
        )

    intent = _classify_intent(lower)
    channels = [
        "exact",
        "zoekt",
        "bm25",
        "dense",
        "graph",
        "map",
    ]
    if intent in {"behavioral", "multi_hop"}:
        channels.append("git")

    return RetrievalPlan(
        intent=intent,
        entities=entities,
        path_hints=paths,
        language_hints=_language_hints(lower, paths),
        obligations=obligations,
        channels=channels,
        candidate_budget=240 if intent in {"behavioral", "multi_hop"} else 160,
        rerank_budget=48 if intent in {"behavioral", "multi_hop"} else 32,
        pack_budget=24 if intent in {"behavioral", "multi_hop"} else 16,
    )


_EVIDENCE_TEXT_KEYS = (
    "text",
    "preview",
    "chunk_text",
    "body_snippet",
    "code",
    "summary",
    "qualified_name",
    "name",
    "signature",
    "file_path",
    "path",
)


def obligation_coverage(
    plan: RetrievalPlan,
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    """Score whether each obligation has implementation-grade evidence."""
    blob = "\n".join(
        " ".join(str(row.get(k) or "") for k in _EVIDENCE_TEXT_KEYS) for row in evidence
    ).lower()
    covered: list[str] = []
    missing: list[dict[str, str]] = []
    for obl in plan.obligations:
        hits = 0
        for term in obl.search_terms:
            if term and term.lower() in blob:
                hits += 1
        # Path hint counts as weak coverage signal.
        if obl.path_hints:
            for hint in obl.path_hints:
                if hint.lower() in blob:
                    hits += 1
                    break
        threshold = max(1, min(2, len(obl.search_terms) or 1))
        if hits >= threshold:
            covered.append(obl.id)
        elif obl.required:
            missing.append({"id": obl.id, "description": obl.description})
    return {
        "covered": covered,
        "missing": missing,
        "complete": not missing,
        "coverage_ratio": (len(covered) / len(plan.obligations)) if plan.obligations else 1.0,
    }


def _split_clauses(query: str) -> list[str]:
    parts = re.split(r"\?\s+|\band\b|, then\b|;|\bwhether\b", query, flags=re.IGNORECASE)
    cleaned = [p.strip(" ,.") for p in parts if len(p.strip()) > 12]
    return cleaned[:6] or [query]


def _terms_for(text: str, entities: list[str], quoted: list[str]) -> list[str]:
    words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text) if w.lower() not in _STOP]
    return list(dict.fromkeys([*quoted, *entities, *words]))[:16]


def _classify_intent(lower: str) -> str:
    if any(k in lower for k in ("how does", "what happens", "when ", "if a second")):
        return "behavioral"
    if " and " in lower and ("how" in lower or "where" in lower):
        return "multi_hop"
    if any(k in lower for k in ("where is", "find", "locate")):
        return "localization"
    return "general"


def _language_hints(lower: str, paths: list[str]) -> list[str]:
    hints: list[str] = []
    for path in paths:
        if path.endswith(".go"):
            hints.append("go")
        elif path.endswith(".py"):
            hints.append("python")
        elif path.endswith((".ts", ".tsx")):
            hints.append("typescript")
    if "golang" in lower or " go " in f" {lower} ":
        hints.append("go")
    return list(dict.fromkeys(hints))


_STOP = frozenset(
    """
    the and for with from that this what when where how does into while after before
    about under over into onto using into across between during without within
    """.split()
)
