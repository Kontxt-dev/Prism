"""Corpus-level IDF statistics for feature reranking."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/-]+")


def tokenize_for_idf(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) > 1}


def refresh_project_idf(repo: Any, project_id: str, *, max_terms: int = 50_000) -> dict[str, float]:
    """Compute and persist corpus IDF; safe to call from index workers."""
    try:
        idf = compute_project_idf(repo, project_id)
        if len(idf) > max_terms:
            # Keep highest-weight (rarest) terms first for storage bound.
            top = sorted(idf.items(), key=lambda kv: kv[1], reverse=True)[:max_terms]
            idf = dict(top)
        persist_idf(repo, project_id, idf)
        return idf
    except Exception as exc:
        logger.warning("idf.refresh_failed", project_id=project_id, error=str(exc))
        return {}


def compute_project_idf(
    repo: Any,
    project_id: str,
) -> dict[str, float]:
    """Compute IDF over active symbols+chunks for a project.

    Returns term -> idf weight. Safe to call with empty corpus.
    """
    df: Counter[str] = Counter()
    n_docs = 0
    try:
        symbols = repo.list_active_symbols_detailed(project_id) or []
    except Exception:
        symbols = []
    for sym in symbols:
        blob = " ".join(
            str(sym.get(k) or "")
            for k in ("qualified_name", "name", "file_path", "signature", "summary")
        )
        tokens = tokenize_for_idf(blob)
        if not tokens:
            continue
        n_docs += 1
        for tok in tokens:
            df[tok] += 1

    try:
        # Best-effort: some repos expose chunk listing
        if hasattr(repo, "list_active_chunks"):
            chunks = repo.list_active_chunks(project_id) or []
            for ch in chunks:
                blob = str(ch.get("text") or ch.get("content") or "")
                tokens = tokenize_for_idf(blob)
                if not tokens:
                    continue
                n_docs += 1
                for tok in tokens:
                    df[tok] += 1
    except Exception:
        pass

    n_docs = max(1, n_docs)
    idf: dict[str, float] = {}
    for term, freq in df.items():
        idf[term] = math.log(1.0 + n_docs / (1.0 + freq))
    logger.info("idf.computed", project_id=project_id, terms=len(idf), docs=n_docs)
    return idf


def persist_idf(repo: Any, project_id: str, idf: dict[str, float]) -> None:
    """Persist IDF map into intelligence store when supported."""
    if hasattr(repo, "set_project_idf"):
        repo.set_project_idf(project_id, idf)
        return
    # Fallback: store as JSON on a cache table if available
    if hasattr(repo, "set_embedding_cache"):
        # Not ideal but avoids hard failure when schema lacks dedicated table.
        logger.debug("idf.persist_skipped", reason="no set_project_idf")


def load_idf(repo: Any, project_id: str) -> dict[str, float]:
    if hasattr(repo, "get_project_idf"):
        data = repo.get_project_idf(project_id)
        if isinstance(data, dict):
            return {str(k): float(v) for k, v in data.items()}
    return {}


def idf_weight(term: str, corpus_idf: dict[str, float] | None, *, n_docs_fallback: int) -> float:
    """Lookup corpus IDF with local fallback."""
    if corpus_idf and term in corpus_idf:
        return float(corpus_idf[term])
    return math.log(1.0 + max(1, n_docs_fallback) / 2.0)
