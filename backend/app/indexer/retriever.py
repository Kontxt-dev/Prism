"""F19 — Hybrid relevant file retriever.

Scoring strategy (RRF — Reciprocal Rank Fusion):
    1. Keyword score: TF-IDF-lite using file path tokens + symbol names + summary
    2. Qdrant semantic score: cosine similarity of the query embedding vs code chunks
    3. RRF merges both ranked lists into a single ranked result

Falls back to keyword-only if Qdrant or LLM API is unavailable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.project_repository import ProjectEdgeRepository, ProjectFileRepository

logger = get_logger(__name__)

_STOP = {
    "a", "an", "the", "is", "it", "to", "of", "and", "or", "in",
    "for", "on", "with", "as", "at", "by", "this", "that", "from",
    "be", "are", "was", "were", "will", "have", "has", "do", "does",
}


@dataclass
class ScoredFile:
    path: str
    language: str | None
    domain: str | None
    summary: str | None
    score: float
    symbol_names: list[str] | None = None
    match_reason: str = ""


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9_]+", text.lower())
    return [t for t in tokens if t not in _STOP and len(t) > 1]


def _path_tokens(path: str) -> set[str]:
    parts = re.split(r"[/\\._\-]", path)
    return {p.lower() for p in parts if len(p) > 1}


def _keyword_score(
    query_tokens: set[str],
    path: str,
    language: str | None,
    domain: str | None,
    summary: str | None,
    symbol_names: list[str] | None,
) -> float:
    """TF-IDF lite score."""
    path_overlap = len(query_tokens & _path_tokens(path)) * 3.0
    summary_tokens = set(_tokenize(summary or ""))
    summary_overlap = len(query_tokens & summary_tokens) * 1.5

    symbol_overlap = 0.0
    if symbol_names:
        sym_tokens = set()
        for name in symbol_names:
            sym_tokens.update(re.findall(r"[a-zA-Z][a-z0-9]*", name))
        sym_tokens = {t.lower() for t in sym_tokens if len(t) > 1}
        symbol_overlap = len(query_tokens & sym_tokens) * 2.0

    domain_bonus = 0.0
    if domain and domain.lower() in query_tokens:
        domain_bonus = 1.0

    lang_bonus = 0.0
    if language and language.lower() in query_tokens:
        lang_bonus = 0.5

    return path_overlap + summary_overlap + symbol_overlap + domain_bonus + lang_bonus


def _rrf(
    keyword_ranks: dict[str, int],
    semantic_ranks: dict[str, int],
    k: int = 60,
) -> dict[str, float]:
    """Reciprocal Rank Fusion of two ranked lists."""
    all_paths = set(keyword_ranks.keys()) | set(semantic_ranks.keys())
    scores: dict[str, float] = {}
    for path in all_paths:
        kw_rank = keyword_ranks.get(path, len(keyword_ranks) + k)
        sem_rank = semantic_ranks.get(path, len(semantic_ranks) + k)
        scores[path] = 1.0 / (k + kw_rank) + 1.0 / (k + sem_rank)
    return scores


async def find_relevant_files(
    project_id: UUID,
    task: str,
    session: AsyncSession,
    limit: int = 15,
) -> list[ScoredFile]:
    """Return files most relevant to `task` from a project."""
    file_repo = ProjectFileRepository(session)
    all_files = await file_repo.list_for_project(project_id, limit=3000)

    if not all_files:
        return []

    query_tokens = set(_tokenize(task))

    # ── Keyword ranking ────────────────────────────────────────────────────
    keyword_scored: list[tuple[str, float]] = []
    file_map: dict[str, object] = {}

    for f in all_files:
        file_map[f.path] = f
        symbols = None
        if f.symbols_json:
            symbols = [s.get("name", "") for s in f.symbols_json.get("symbols", [])]
        score = _keyword_score(
            query_tokens,
            f.path,
            f.language,
            getattr(f, "domain", None),
            f.summary,
            symbols,
        )
        keyword_scored.append((f.path, score))

    keyword_scored.sort(key=lambda x: x[1], reverse=True)
    graph_expanded: set[str] = set()
    seed_paths = {path for path, score in keyword_scored[:12] if score > 0}
    if seed_paths:
        edge_repo = ProjectEdgeRepository(session)
        graph_expanded = await edge_repo.neighbors(project_id, seed_paths, hops=2, limit=80)
        for path in graph_expanded:
            if path not in file_map:
                continue
            if path in seed_paths:
                continue
            keyword_scored.append((path, 0.75))

    keyword_scored.sort(key=lambda x: x[1], reverse=True)
    keyword_ranks = {path: rank + 1 for rank, (path, _) in enumerate(keyword_scored)}

    # ── Semantic ranking (Qdrant) ──────────────────────────────────────────
    semantic_ranks: dict[str, int] = {}
    try:
        from app.indexer.embedder import search_similar
        from app.config import settings

        if settings.google_api_key:
            semantic_hits = await search_similar(str(project_id), task, limit=min(limit * 2, 30))
            # Deduplicate by path (multiple chunks per file)
            seen_paths: list[str] = []
            for hit in semantic_hits:
                p = hit.get("path", "")
                if p and p not in seen_paths:
                    seen_paths.append(p)
            semantic_ranks = {path: rank + 1 for rank, path in enumerate(seen_paths)}
    except Exception as e:
        logger.debug("retriever.semantic_skip", reason=str(e))

    # ── RRF merge ──────────────────────────────────────────────────────────
    if semantic_ranks:
        fused = _rrf(keyword_ranks, semantic_ranks)
    else:
        # Keyword only
        fused = {path: 1.0 / (60 + rank) for path, rank in keyword_ranks.items()}

    sorted_paths = sorted(fused.items(), key=lambda x: x[1], reverse=True)

    results: list[ScoredFile] = []
    for path, score in sorted_paths[:limit]:
        f = file_map.get(path)
        if f is None:
            continue
        symbols = None
        if f.symbols_json:
            symbols = [s.get("name", "") for s in f.symbols_json.get("symbols", [])]
        reason = "semantic+keyword" if path in semantic_ranks else "keyword"
        if path in graph_expanded and path not in seed_paths:
            reason = "graph+" + reason
        results.append(ScoredFile(
            path=f.path,
            language=f.language,
            domain=getattr(f, "domain", None),
            summary=f.summary,
            score=score,
            symbol_names=symbols,
            match_reason=reason,
        ))

    return results
