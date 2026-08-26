from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.config import settings
from app.core.logging import get_logger
from app.intelligence.neural_rerank import _build_doc_text
from app.intelligence.retrieval import candidate_key

logger = get_logger(__name__)

VOYAGE_RERANK_URL = "https://api.voyageai.com/v1/rerank"

_VOYAGE_SUMMARY_CHARS = 1200
_VOYAGE_CODE_CHARS = 4000


class RerankUnavailable(RuntimeError):
    pass


def _rerank_sync(
    query: str, documents: list[str], *, top_k: int, timeout: float
) -> list[tuple[int, float]]:
    last_error: Exception | None = None
    for attempt in range(settings.voyage_retry_max):
        try:
            resp = httpx.post(
                VOYAGE_RERANK_URL,
                headers={
                    "Authorization": f"Bearer {settings.voyage_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "query": query,
                    "documents": documents,
                    "model": settings.voyage_rerank_model,
                    "top_k": top_k,
                },
                timeout=timeout,
            )
        except httpx.HTTPError as exc:
            last_error = exc
        else:
            if resp.status_code == 200:
                data = resp.json()
                return [
                    (int(item["index"]), float(item.get("relevance_score") or 0.0))
                    for item in data["data"]
                ]
            last_error = RuntimeError(
                f"Voyage rerank request failed: {resp.status_code} {resp.text[:500]}"
            )
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
            retry_after = resp.headers.get("Retry-After")
            if retry_after is not None:
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = 1.5 * (attempt + 1)
            else:
                delay = 1.5 * (attempt + 1)
            if attempt + 1 < settings.voyage_retry_max:
                time.sleep(delay)
            continue
        if attempt + 1 < settings.voyage_retry_max:
            time.sleep(1.5 * (attempt + 1))
    logger.error("voyage_rerank.failed", error=str(last_error))
    raise RerankUnavailable(f"Voyage rerank request failed: {last_error}")


async def voyage_rerank(
    query: str,
    candidates: list[dict[str, Any]],
    *,
    top_k: int,
) -> list[tuple[str, float]]:
    """Return (candidate_key, relevance_score) pairs ordered best-first.

    Callers must fold the relevance score back into each row's ``score``:
    downstream stages rank by ``score`` and ignore list position.
    """
    if not candidates:
        return []
    if not settings.voyage_api_key:
        raise RerankUnavailable("VOYAGE_API_KEY is not configured")

    key_order: list[str] = []
    documents: list[str] = []
    for i, row in enumerate(candidates):
        key_order.append(candidate_key(row, i))
        documents.append(
            _build_doc_text(
                row,
                summary_chars=_VOYAGE_SUMMARY_CHARS,
                code_chars=_VOYAGE_CODE_CHARS,
            )
        )

    timeout = float(settings.voyage_rerank_timeout_sec)
    scored = await asyncio.wait_for(
        asyncio.to_thread(_rerank_sync, query, documents, top_k=top_k, timeout=timeout),
        timeout=timeout * settings.voyage_retry_max + 1.0,
    )
    return [(key_order[i], score) for i, score in scored if 0 <= i < len(key_order)]
