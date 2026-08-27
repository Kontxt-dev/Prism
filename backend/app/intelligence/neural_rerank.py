"""Neural pointwise cross-encoder reranker (optional).

Uses sentence-transformers CrossEncoder when available and enabled.
Falls back to lexical cross_encode_rerank on any failure.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.config import settings
from app.core.logging import get_logger
from app.intelligence.cross_encoder_rerank import cross_encode_rerank

logger = get_logger(__name__)


def _build_doc_text(
    hit: dict[str, Any],
    *,
    summary_chars: int = 400,
    code_chars: int = 800,
) -> str:
    """Render a hit as reranker input.

    Defaults are sized for the local 512-token cross-encoder; hosted rerankers
    with larger context should pass bigger budgets.
    """
    parts = [
        hit.get("qualified_name") or hit.get("name") or "",
        hit.get("file_path") or "",
        hit.get("signature") or "",
        (hit.get("summary") or "")[:summary_chars],
        (hit.get("chunk_text") or hit.get("body_snippet") or "")[:code_chars],
    ]
    return "\n".join(p for p in parts if p)


@lru_cache(maxsize=1)
def _load_cross_encoder():
    model_name = getattr(settings, "neural_reranker_model", None) or "jinaai/jina-reranker-v2-base-multilingual"
    try:
        from sentence_transformers import CrossEncoder

        model = CrossEncoder(model_name, max_length=512)
        logger.info("neural_reranker.loaded", model=model_name)
        return model
    except Exception as exc:
        logger.warning("neural_reranker.unavailable", error=str(exc), model=model_name)
        return None


def neural_rerank(
    rows: list[dict[str, Any]],
    *,
    query: str,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Rerank hits with a neural cross-encoder when enabled; else lexical CE."""
    if not rows:
        return []
    enabled = bool(getattr(settings, "neural_reranker_enabled", False))
    if not enabled:
        return cross_encode_rerank(rows, query=query, limit=limit)

    model = _load_cross_encoder()
    if model is None:
        return cross_encode_rerank(rows, query=query, limit=limit)

    shortlist = rows[: max(limit or len(rows), 1)]
    try:
        pairs = [(query, _build_doc_text(hit)) for hit in shortlist]
        scores = model.predict(pairs)
        scored: list[dict[str, Any]] = []
        for hit, score in zip(shortlist, scores, strict=False):
            row = dict(hit)
            base = float(hit.get("score") or 0.0)
            neural = float(score)
            row["neural_score"] = round(neural, 4)
            row["score"] = base + 0.5 * neural
            channels = set(row.get("match_channels") or [])
            channels.add("neural_ce")
            row["match_channels"] = sorted(channels)
            scored.append(row)
        scored.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
        rest = rows[len(shortlist) :]
        return (scored + rest)[:limit] if limit else scored + rest
    except Exception as exc:
        logger.warning("neural_reranker.failed", error=str(exc))
        return cross_encode_rerank(rows, query=query, limit=limit)
