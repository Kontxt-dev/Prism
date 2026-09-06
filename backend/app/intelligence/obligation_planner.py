"""Obligation-driven hierarchical retrieval planning."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Literal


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
    source: str = "heuristic"  # heuristic | llm


def plan_obligations(query: str) -> RetrievalPlan:
    """Parse a natural-language code question into independently testable obligations.

    Project-agnostic heuristic only — never injects repo-specific symbols or paths.
    """
    q = (query or "").strip()
    lower = q.lower()
    entities = list(dict.fromkeys(_ENTITY_RE.findall(q)))[:12]
    paths = list(dict.fromkeys(_PATH_RE.findall(q)))[:8]
    quoted = list(dict.fromkeys(_QUOTED_RE.findall(q)))[:8]

    obligations: list[Obligation] = []
    or_entities = _split_or_entities(q)
    if len(or_entities) >= 2:
        obligations = _obligations_from_or_entities(q, or_entities)
    else:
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

    return _finalize_plan(query=q, lower=lower, entities=entities, paths=paths, obligations=obligations)


async def plan_obligations_async(
    query: str,
    gateway: Any | None = None,
    *,
    stage: Literal["retrieval", "rerank"] = "retrieval",
    timeout_sec: float | None = None,
) -> RetrievalPlan:
    """LLM sub-question decomposition with heuristic fallback.

    ``retrieval`` keeps global query context for first-pass recall (plus OR-split).
    ``rerank`` uses LLM decomposition for fine-grained pack/rerank scoring.
    """
    if stage == "retrieval":
        return plan_obligations(query)

    from app.config import settings

    if not getattr(settings, "retrieval_llm_obligations_enabled", True):
        return plan_obligations(query)

    try:
        if gateway is None:
            from app.infrastructure.llm_gateway import get_llm_gateway

            gateway = get_llm_gateway()
        if gateway is None or not getattr(gateway, "is_configured", lambda: False)():
            return plan_obligations(query)

        timeout = timeout_sec
        if timeout is None:
            timeout = float(getattr(settings, "retrieval_llm_obligations_timeout_sec", 4.0) or 4.0)
        raw = await asyncio.wait_for(gateway.plan_obligations(query), timeout=timeout)
    except Exception:
        return plan_obligations(query)

    if not raw:
        return plan_obligations(query)

    mapped = _obligations_from_llm_payload(raw, query=query)
    if not mapped:
        return plan_obligations(query)

    q = (query or "").strip()
    lower = q.lower()
    entities = list(dict.fromkeys(_ENTITY_RE.findall(q)))[:12]
    paths = list(dict.fromkeys(_PATH_RE.findall(q)))[:8]
    plan = _finalize_plan(
        query=q,
        lower=lower,
        entities=entities,
        paths=paths,
        obligations=mapped,
    )
    plan.source = "llm"
    return plan


def _finalize_plan(
    *,
    query: str,
    lower: str,
    entities: list[str],
    paths: list[str],
    obligations: list[Obligation],
) -> RetrievalPlan:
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
        source="heuristic",
    )


def _obligations_from_llm_payload(payload: list[dict[str, Any]], *, query: str) -> list[Obligation]:
    from app.context.obligations import sanitize_search_terms

    out: list[Obligation] = []
    for idx, row in enumerate(payload[:4], start=1):
        if not isinstance(row, dict):
            continue
        desc = str(row.get("description") or "").strip()[:200]
        if len(desc) < 8:
            continue
        terms = sanitize_search_terms(
            [str(t) for t in (row.get("search_terms") or []) if str(t).strip()],
            limit=8,
        )
        # Drop invented CamelCase APIs not present in the user query.
        q_l = (query or "").lower()
        safe_terms: list[str] = []
        for t in terms:
            if not t:
                continue
            if t.lower() in q_l or t in (query or ""):
                safe_terms.append(t)
                continue
            # Allow short lowercase domain words (rtmp, hls, ffmpeg).
            if t.isidentifier() and t[0].islower() and t.lower() == t and len(t) >= 3:
                safe_terms.append(t)
                continue
            if " " in t or "/" in t or t.startswith("regex:"):
                # Prefer path-like only when they appear in the query.
                if t.lower() in q_l:
                    safe_terms.append(t)
                continue
            # Reject PascalCase / snake identifiers not in the query.
            if any(c.isupper() for c in t[1:]) or "_" in t:
                continue
            safe_terms.append(t)
        if not safe_terms:
            safe_terms = _terms_for(desc, [], [])[:6]
        oid = str(row.get("id") or f"o{idx}").strip()[:40] or f"o{idx}"
        required = bool(row.get("required", True))
        out.append(
            Obligation(
                id=oid,
                description=desc,
                search_terms=safe_terms[:8],
                path_hints=[],
                required=required,
            )
        )
    return out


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
        if obl.id in {"callers", "consumers"}:
            files_by_term: dict[str, set[str]] = {}
            for term in obl.search_terms:
                t = (term or "").lower()
                if not t:
                    continue
                for row in evidence:
                    text = " ".join(str(row.get(k) or "") for k in _EVIDENCE_TEXT_KEYS).lower()
                    if t in text:
                        path = str(row.get("file_path") or row.get("path") or "").replace("\\", "/")
                        if path:
                            files_by_term.setdefault(t, set()).add(path)
            ok = any(len(files) >= 2 for files in files_by_term.values())
            if ok:
                covered.append(obl.id)
            elif obl.required:
                missing.append({"id": obl.id, "description": obl.description})
            continue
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
        threshold = max(1, min(obl.min_channel_hits, len(obl.search_terms) or 1))
        if obl.min_channel_hits <= 1:
            threshold = 1
        elif len(obl.search_terms) >= 2:
            threshold = max(1, min(2, len(obl.search_terms)))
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
    parts = re.split(
        r"\?\s+|\band\b|, then\b|;|\bwhether\b|\bvs\.?\b|\bversus\b|"
        r"\bafter\b|\bbefore\b|\bwithout\b|\bacross\b|\bbetween\b",
        query,
        flags=re.IGNORECASE,
    )
    cleaned = [p.strip(" ,.") for p in parts if len(p.strip()) > 12]
    return cleaned[:6] or [query]


def _split_or_entities(query: str) -> list[str]:
    """Extract distinct entities from OR/either phrasing in the user query."""
    q = (query or "").strip()
    if not q or not re.search(r"\bor\b|\beither\b", q, re.IGNORECASE):
        return []
    parts = re.split(r"\s+(?:or|either)\s+", q, flags=re.IGNORECASE)
    if len(parts) < 2:
        return []
    entities: list[str] = []
    for part in parts:
        for token in _ENTITY_RE.findall(part):
            low = token.lower()
            if len(token) < 3 or low in _STOP:
                continue
            if token.islower() and len(token) < 5:
                continue
            entities.append(token)
    return list(dict.fromkeys(entities))[:4]


def _shared_query_terms(query: str, or_entities: list[str]) -> list[str]:
    """Domain tail terms shared across OR branches (semantic view, activity, etc.)."""
    skip = {e.lower() for e in or_entities}
    words = [
        w
        for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query or "")
        if w.lower() not in _STOP and w.lower() not in skip
    ]
    return list(dict.fromkeys(words))[:10]


def _obligations_from_or_entities(query: str, or_entities: list[str]) -> list[Obligation]:
    shared = _shared_query_terms(query, or_entities)
    obligations: list[Obligation] = []
    for idx, ent in enumerate(or_entities, start=1):
        terms = list(dict.fromkeys([ent, *shared]))[:8]
        obligations.append(
            Obligation(
                id=f"o{idx}",
                description=f"{ent}: {(query or '')[:160]}",
                search_terms=terms,
                path_hints=[],
                required=True,
                min_channel_hits=1,
            )
        )
    return obligations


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
