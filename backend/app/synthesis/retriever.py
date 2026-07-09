"""Synthesis Retriever — multi-signal candidate retrieval.

Seven parallel signals, all deterministic (no LLM):
  1. Symbol name search    — project_symbols table, token overlap on name
  2. File keyword match    — path tokens + domain + language
  3. Stack frame anchors   — exact file paths from parsed error traces
  4. Import graph expand   — 2-hop BFS from seed paths
  5. Hot context boost     — active files, recent edits, selection from Redis
  6. Ticket keyword match  — acceptance criteria tokens → symbol search
  7. Semantic recall       — Qdrant fallback ONLY when structural confidence < 0.4

Returns RankedCandidate list (15–30 files), each with score + matched symbols.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.project_repository import ProjectEdgeRepository, ProjectFileRepository, ProjectSymbolRepository
from app.schemas.synthesis import ErrorContext, ScoredFile, ScoredSymbol, TicketContext

logger = get_logger(__name__)

_STOP = {
    "a", "an", "the", "is", "it", "to", "of", "and", "or", "in",
    "for", "on", "with", "as", "at", "by", "this", "that", "from",
    "be", "are", "was", "were", "will", "have", "has", "do", "does",
    "get", "set", "add", "use", "new", "fix", "bug", "error", "issue",
}


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9_]*", text.lower())
    return {t for t in tokens if t not in _STOP and len(t) > 2}


def _path_tokens(path: str) -> set[str]:
    parts = re.split(r"[/\\._\-]", path)
    return {p.lower() for p in parts if len(p) > 2}


def _rrf(*rank_lists: dict[str, int], k: int = 60) -> dict[str, float]:
    """Reciprocal Rank Fusion over N ranked lists."""
    all_keys: set[str] = set()
    for rl in rank_lists:
        all_keys.update(rl.keys())
    scores: dict[str, float] = {}
    for key in all_keys:
        score = 0.0
        for rl in rank_lists:
            rank = rl.get(key, len(rl) + k)
            score += 1.0 / (k + rank)
        scores[key] = score
    return scores


async def retrieve_candidates(
    project_id: UUID,
    task: str,
    session: AsyncSession,
    *,
    error_context: ErrorContext | None = None,
    ticket_context: TicketContext | None = None,
    hot_context: dict | None = None,
    limit: int = 25,
) -> list[ScoredFile]:
    """Return ranked candidate files for a task.

    Returns at most `limit` files, each with a score and matched symbols.
    """
    query_tokens = _tokenize(task)

    # Add ticket AC tokens if available
    if ticket_context:
        for ac in ticket_context.acceptance_criteria:
            query_tokens.update(_tokenize(ac))
        query_tokens.update(_tokenize(ticket_context.title))
        query_tokens.update(_tokenize(ticket_context.description[:500]))

    file_repo = ProjectFileRepository(session)
    sym_repo = ProjectSymbolRepository(session)
    edge_repo = ProjectEdgeRepository(session)

    all_files = await file_repo.list_for_project(project_id, limit=50000)
    if not all_files:
        return []

    file_map = {f.path: f for f in all_files}

    # ── Signal 1: Symbol name search ─────────────────────────────────────────
    symbol_hits = await sym_repo.search_by_name(project_id, query_tokens, limit=100)
    sym_by_path: dict[str, list] = {}
    for sym in symbol_hits:
        sym_by_path.setdefault(sym.path, []).append(sym)

    symbol_ranks: dict[str, int] = {}
    for rank, path in enumerate(sym_by_path.keys()):
        symbol_ranks[path] = rank + 1

    # ── Signal 2: File keyword match ─────────────────────────────────────────
    file_scores: list[tuple[str, float]] = []
    for f in all_files:
        path_overlap = len(query_tokens & _path_tokens(f.path)) * 3.0
        domain_bonus = 1.5 if (f.domain and f.domain.lower() in query_tokens) else 0.0
        lang_bonus = 0.5 if (f.language and f.language.lower() in query_tokens) else 0.0
        score = path_overlap + domain_bonus + lang_bonus
        if score > 0:
            file_scores.append((f.path, score))

    file_scores.sort(key=lambda x: x[1], reverse=True)
    keyword_ranks: dict[str, int] = {path: rank + 1 for rank, (path, _) in enumerate(file_scores)}

    # ── Signal 3: Stack frame anchors ─────────────────────────────────────────
    anchor_paths: set[str] = set()
    anchor_ranks: dict[str, int] = {}
    if error_context:
        for frame in error_context.stack_frames:
            if frame.in_app and frame.path:
                # Normalize: strip leading slashes, match against relative paths
                raw = frame.path.replace("\\", "/").lstrip("/")
                # Try exact match first, then suffix match
                matched = raw if raw in file_map else None
                if not matched:
                    for fp in file_map:
                        if fp.endswith(raw) or raw.endswith(fp):
                            matched = fp
                            break
                if matched:
                    anchor_paths.add(matched)
        anchor_ranks = {path: rank + 1 for rank, path in enumerate(sorted(anchor_paths))}

    # ── Signal 4: Import graph expand from seed paths ─────────────────────────
    seed_paths: set[str] = set()
    seed_paths.update(anchor_paths)
    for path, _ in file_scores[:10]:
        seed_paths.add(path)
    for path in list(symbol_ranks.keys())[:10]:
        seed_paths.add(path)

    graph_expanded: set[str] = set()
    if seed_paths:
        neighbors = await edge_repo.neighbors(project_id, seed_paths, hops=2, limit=80)
        graph_expanded = neighbors - seed_paths

    graph_ranks: dict[str, int] = {
        path: rank + 1 for rank, path in enumerate(sorted(graph_expanded))
    }

    # ── Signal 5: Hot context boost ───────────────────────────────────────────
    hot_ranks: dict[str, int] = {}
    if hot_context:
        hot_paths: list[str] = []
        sel = hot_context.get("selection")
        if sel and sel.get("path"):
            hot_paths.append(sel["path"])
        for edit in hot_context.get("recent_edits", []):
            p = edit.get("path", "")
            if p and p not in hot_paths:
                hot_paths.append(p)
        for p in hot_context.get("active_files", []):
            if p not in hot_paths:
                hot_paths.append(p)
        hot_ranks = {path: rank + 1 for rank, path in enumerate(hot_paths[:20]) if path in file_map}

    # ── Fuse all signals ──────────────────────────────────────────────────────
    # Anchor paths get a hard boost (multiplied after fusion)
    fused = _rrf(symbol_ranks, keyword_ranks, anchor_ranks, graph_ranks, hot_ranks)

    # Apply anchor multiplier
    for path in anchor_paths:
        if path in fused:
            fused[path] *= 3.0

    sorted_paths = sorted(fused.items(), key=lambda x: x[1], reverse=True)

    # ── Confidence check — optional semantic fallback ─────────────────────────
    top_score = sorted_paths[0][1] if sorted_paths else 0.0
    if top_score < 0.04:  # very low structural confidence
        logger.debug("retriever.low_confidence", top_score=top_score, task=task[:80])
        semantic_paths = await _semantic_fallback(project_id, task, session, limit=10)
        sem_ranks = {p: rank + 1 for rank, p in enumerate(semantic_paths)}
        fused = _rrf(fused, sem_ranks)
        sorted_paths = sorted(fused.items(), key=lambda x: x[1], reverse=True)

    # ── Build ScoredFile results ──────────────────────────────────────────────
    results: list[ScoredFile] = []
    for path, score in sorted_paths[:limit]:
        f = file_map.get(path)
        if f is None:
            continue

        # Build matched symbols for this file
        matched_syms: list[ScoredSymbol] = []
        for sym in sym_by_path.get(path, []):
            matched_syms.append(ScoredSymbol(
                path=sym.path,
                name=sym.name,
                kind=sym.kind,
                line_start=sym.line_start,
                line_end=sym.line_end,
                parent=sym.parent,
                signature=sym.signature,
                score=score,
                match_reason="symbol_match",
            ))

        reason_parts = []
        if path in anchor_paths:
            reason_parts.append("stack_anchor")
        if path in symbol_ranks:
            reason_parts.append("symbol")
        if path in keyword_ranks:
            reason_parts.append("keyword")
        if path in graph_expanded:
            reason_parts.append("graph")
        if path in hot_ranks:
            reason_parts.append("hot")

        results.append(ScoredFile(
            path=path,
            language=f.language,
            domain=getattr(f, "domain", None),
            score=score,
            match_reason="+".join(reason_parts) or "unknown",
            matched_symbols=matched_syms,
        ))

    return results


async def _semantic_fallback(
    project_id: UUID,
    task: str,
    session: AsyncSession,
    limit: int = 10,
) -> list[str]:
    """Qdrant semantic search — only called when structural confidence is very low."""
    try:
        from app.config import settings
        if not settings.google_api_key:
            return []
        from app.indexer.embedder import search_similar
        hits = await search_similar(str(project_id), task, limit=limit * 2)
        seen: list[str] = []
        for hit in hits:
            p = hit.get("path", "")
            if p and p not in seen:
                seen.append(p)
        return seen[:limit]
    except Exception as exc:
        logger.debug("retriever.semantic_fallback.error", error=str(exc))
        return []
