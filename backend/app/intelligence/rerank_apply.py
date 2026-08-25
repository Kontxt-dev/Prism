"""Apply Voyage (or compatible) rerank scores back onto retrieval hit dicts."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.config import settings
from app.intelligence.retrieval import candidate_key

RerankFn = Callable[..., Awaitable[list[tuple[str, float]]]]


async def apply_voyage_rerank_to_hits(
    query: str,
    hits: list[dict[str, Any]],
    *,
    top_k: int,
    voyage_rerank_fn: RerankFn | None = None,
    tag: str = "voyage_rerank_final",
    weight: float | None = None,
) -> list[dict[str, Any]]:
    """Rerank hits with Voyage and fold relevance into row scores.

    Returns the original list unchanged when rerank is disabled, unavailable,
    or yields no scores.
    """
    if not hits or voyage_rerank_fn is None:
        return hits

    shortlist = list(hits)[: max(top_k, 100)]
    try:
        scored = await voyage_rerank_fn(query, shortlist, top_k=len(shortlist))
    except Exception:
        return hits

    if not scored:
        return hits

    w = weight if weight is not None else float(settings.retrieval_voyage_rerank_weight)
    order = [str(key) for key, _ in scored]
    relevance = {str(key): float(score) for key, score in scored}
    return _reorder_by_keys(
        list(hits),
        shortlist,
        order,
        tag=tag,
        relevance=relevance,
        weight=w,
    )


def _reorder_by_keys(
    fused: list[dict[str, Any]],
    shortlist: list[dict[str, Any]],
    order: list[str],
    *,
    tag: str,
    relevance: dict[str, float] | None = None,
    weight: float = 1.0,
) -> list[dict[str, Any]]:
    by_key = {candidate_key(h, i): h for i, h in enumerate(shortlist)}
    index_of = {candidate_key(h, i): i for i, h in enumerate(shortlist)}

    base_scores = [float(h.get("score") or 0.0) for h in shortlist]
    score_floor = min(base_scores) if base_scores else 0.0
    score_ceiling = max(base_scores) if base_scores else 0.0
    span = max(score_ceiling - score_floor, 1e-6)

    reordered: list[dict[str, Any]] = []
    seen_k: set[str] = set()
    for key in order:
        k = str(key)
        row = by_key.get(k)
        if row is None or k in seen_k:
            continue
        seen_k.add(k)
        hit = dict(row)
        channels = set(hit.get("match_channels") or [])
        channels.add(tag)
        hit["match_channels"] = sorted(channels)
        if relevance is not None:
            rel = float(relevance.get(k, 0.0))
            hit[f"{tag}_score"] = round(rel, 4)
            hit["rerank_score"] = round(rel, 4)
            hit["score"] = score_floor + span * (1.0 + weight * rel)
        reordered.append(hit)

    trailing = [(index_of[k], by_key[k]) for k in by_key if k not in seen_k]
    trailing.sort(key=lambda pair: pair[0])
    for _, row in trailing:
        hit = dict(row)
        if relevance is not None:
            hit["score"] = min(float(hit.get("score") or 0.0), score_floor)
        reordered.append(hit)

    return reordered + fused[len(shortlist) :]
