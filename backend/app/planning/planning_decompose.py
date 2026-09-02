"""Pre-search planning brief — intent, axes, and search seeds (no path invention)."""

from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.planning.blast_radius import infer_file_domain
from app.planning.critic import CANONICAL_AXES, canonicalize_axis
from app.planning.grounding import distinctive_tokens, extract_terms, is_high_df_token
from app.planning.ledger import PlanningLedger
from app.planning.repo_profile import repo_profile_decided_axes

_PATH_RE = re.compile(r"`([^`]+)`|(?:\b[\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|vue)\b)")


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip().lstrip("./")


@dataclass
class PlanningBrief:
    goal: str = ""
    entities: list[str] = field(default_factory=list)
    surfaces: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)
    forbidden_axes: list[str] = field(default_factory=list)
    must_read_stems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _paths_from_request(text: str, indexed: set[str]) -> list[str]:
    out: list[str] = []
    for m in _PATH_RE.finditer(text or ""):
        raw = m.group(1) if m.group(1) else m.group(0)
        n = _norm(raw or "")
        if n and n in indexed and n not in out:
            out.append(n)
    return out


def _infer_forbidden_axes(request: str, indexed: set[str], profile: dict[str, Any]) -> set[str]:
    forbidden = set(repo_profile_decided_axes(profile))
    lower = (request or "").lower()
    named_paths = _paths_from_request(request, indexed)

    for path in named_paths:
        domain = infer_file_domain(path) or ""
        if domain in {"frontend"} or "/layout" in path.lower() or "/components/" in path.lower():
            forbidden.add("display_surface")
        if "/stores/" in path.lower() or "store" in Path(path).stem.lower():
            forbidden.add("state_owner")

    ui_terms = ("sidebar", "header", "chrome", "nav ", "navbar", "layout")
    if any(t in lower for t in ui_terms) and named_paths:
        forbidden.add("display_surface")

    store_terms = ("store", "persist", "localstorage", "redux", "zustand")
    if any(t in lower for t in store_terms) and named_paths:
        forbidden.add("state_owner")

    reuse_terms = ("reuse", "match", "follow", "styling", "style", "same as")
    if any(t in lower for t in reuse_terms):
        for tok in distinctive_tokens(request):
            if not is_high_df_token(tok) and len(tok) >= 3:
                forbidden.add("extend_vs_create")

    return {a for a in forbidden if a in CANONICAL_AXES}


def _search_queries_heuristic(request: str, entities: list[str]) -> list[str]:
    parts = [request.strip()]
    for e in entities[:4]:
        if e and e.lower() not in request.lower():
            parts.append(e)
    blob = " ".join(parts)
    queries: list[str] = []
    if blob:
        queries.append(blob[:240])
    tokens = [t for t in distinctive_tokens(request) if not is_high_df_token(t) and len(t) >= 3]
    if len(tokens) >= 2:
        queries.append(" ".join(tokens[:5])[:180])
    out: list[str] = []
    seen: set[str] = set()
    for q in queries:
        key = q.lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(q)
    return out[:5]


def build_planning_brief_heuristic(
    ledger: PlanningLedger,
    *,
    indexed: set[str],
    profile: dict[str, Any] | None = None,
) -> PlanningBrief:
    request = (ledger.original_request or "").strip()
    profile = profile if isinstance(profile, dict) else (ledger.progress.get("repo_profile") or {})
    terms = extract_terms(request, indexed)
    entities = list(dict.fromkeys(
        [t for t in (terms.get("identifiers") or []) if t][:8]
        + [Path(p).stem for p in _paths_from_request(request, indexed)][:6]
    ))
    surfaces: list[str] = []
    lower = request.lower()
    for tok in ("sidebar", "header", "chrome", "layout", "nav"):
        if tok in lower:
            surfaces.append(tok)

    constraints: list[str] = []
    for phrase in ("reuse", "persist", "do not edit every", "don't edit every", "not every"):
        if phrase in lower:
            constraints.append(phrase)

    must_read: list[str] = []
    for tok in distinctive_tokens(request):
        if tok.lower() in {"toast", "styling", "style", "hook", "component"}:
            must_read.append(tok.lower())

    forbidden = sorted(_infer_forbidden_axes(request, indexed, profile))
    acceptance = [request] if request else []

    return PlanningBrief(
        goal=request,
        entities=entities,
        surfaces=surfaces,
        constraints=constraints,
        acceptance=acceptance,
        search_queries=_search_queries_heuristic(request, entities),
        forbidden_axes=forbidden,
        must_read_stems=list(dict.fromkeys(must_read)),
    )


async def build_planning_brief(
    ledger: PlanningLedger,
    *,
    gateway: Any | None,
    indexed: set[str],
    profile: dict[str, Any] | None = None,
) -> PlanningBrief:
    from app.config import settings as cfg

    profile = profile if isinstance(profile, dict) else (ledger.progress.get("repo_profile") or {})
    heuristic = build_planning_brief_heuristic(ledger, indexed=indexed, profile=profile)

    if not getattr(cfg, "planning_decompose_enabled", True):
        ledger.progress["planning_brief"] = heuristic.to_dict()
        return heuristic

    if gateway is None or not hasattr(gateway, "plan_planning_brief"):
        ledger.progress["planning_brief"] = heuristic.to_dict()
        return heuristic

    try:
        if hasattr(gateway, "is_configured") and not gateway.is_configured():
            ledger.progress["planning_brief"] = heuristic.to_dict()
            return heuristic
    except Exception:
        pass

    timeout = float(getattr(cfg, "planning_decompose_timeout_sec", 4.0) or 4.0)
    try:
        raw = await asyncio.wait_for(
            gateway.plan_planning_brief(
                ledger.original_request or "",
                answer_log=ledger.task_ledger.get("answer_log") or [],
            ),
            timeout=timeout,
        )
    except Exception:
        ledger.progress["planning_brief"] = heuristic.to_dict()
        return heuristic

    if not isinstance(raw, dict):
        ledger.progress["planning_brief"] = heuristic.to_dict()
        return heuristic

    brief = PlanningBrief(
        goal=str(raw.get("goal") or heuristic.goal),
        entities=[str(x) for x in (raw.get("entities") or []) if x][:12] or heuristic.entities,
        surfaces=[str(x) for x in (raw.get("surfaces") or []) if x][:8] or heuristic.surfaces,
        constraints=[str(x) for x in (raw.get("constraints") or []) if x][:8] or heuristic.constraints,
        acceptance=[str(x) for x in (raw.get("acceptance") or []) if x][:12] or heuristic.acceptance,
        search_queries=[str(x) for x in (raw.get("search_queries") or []) if x][:5] or heuristic.search_queries,
        forbidden_axes=[],
        must_read_stems=[str(x) for x in (raw.get("must_read_stems") or []) if x][:8] or heuristic.must_read_stems,
    )
    forbidden = set(heuristic.forbidden_axes)
    for ax in raw.get("forbidden_axes") or []:
        canon = canonicalize_axis(str(ax), explicit=str(ax) if str(ax) in CANONICAL_AXES else None)
        if canon in CANONICAL_AXES:
            forbidden.add(canon)
    brief.forbidden_axes = sorted(forbidden)
    # Validate search queries — only keep terms from request
    req_lower = (ledger.original_request or "").lower()
    clean_queries: list[str] = []
    for q in brief.search_queries:
        q = str(q).strip()
        if not q:
            continue
        if any(w in req_lower for w in q.lower().split() if len(w) >= 4):
            clean_queries.append(q[:240])
        elif q.lower() in req_lower:
            clean_queries.append(q[:240])
    if not clean_queries:
        clean_queries = heuristic.search_queries
    brief.search_queries = clean_queries[:5]

    ledger.progress["planning_brief"] = brief.to_dict()
    return brief


def merged_assemble_query(ledger: PlanningLedger) -> str:
    """Primary retrieval query from request + brief search seeds."""
    brief_raw = ledger.progress.get("planning_brief") or {}
    parts = [ledger.original_request or ""]
    if isinstance(brief_raw, dict):
        goal = str(brief_raw.get("goal") or "").strip()
        if goal and goal not in parts[0]:
            parts.append(goal)
        for q in (brief_raw.get("search_queries") or [])[:2]:
            if q and str(q) not in parts[0]:
                parts.append(str(q))
    reflection = str(ledger.progress.get("reflection") or "").strip()
    if reflection and "deepen" in reflection.lower():
        parts.append(reflection)
    return " ".join(p for p in parts if p).strip()[:2000]
