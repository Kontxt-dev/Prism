"""Conditional listwise neural / LLM reranking for ambiguous shortlists."""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _is_ambiguous(hits: list[dict[str, Any]], threshold: float) -> bool:
    if len(hits) < 3:
        return False
    top = [float(h.get("score") or 0.0) for h in hits[:5]]
    if not top:
        return False
    return (max(top) - min(top)) <= threshold


async def maybe_listwise_rerank(
    fused: list[dict[str, Any]],
    *,
    query: str,
    select_limit: int,
) -> list[dict[str, Any]]:
    """Apply neural listwise only when enabled and top scores are ambiguous."""
    if not fused or not settings.listwise_neural_enabled:
        return fused
    threshold = float(settings.listwise_ambiguity_threshold)
    shortlist_n = max(settings.retrieval_listwise_candidates, select_limit)
    shortlist = fused[:shortlist_n]
    if not _is_ambiguous(shortlist, threshold):
        return fused

    try:
        # Prefer CrossEncoder-style batch scoring as a cheap listwise proxy when
        # the dedicated listwise model isn't installed.
        from app.intelligence.neural_rerank import neural_rerank

        reordered = neural_rerank(shortlist, query=query, limit=len(shortlist))
        for row in reordered:
            channels = set(row.get("match_channels") or [])
            channels.add("listwise_neural")
            row["match_channels"] = sorted(channels)
        return reordered + fused[len(shortlist) :]
    except Exception as exc:
        logger.warning("listwise_neural.failed", error=str(exc))
        return fused
