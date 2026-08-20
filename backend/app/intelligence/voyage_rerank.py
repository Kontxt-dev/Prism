from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.config import settings
from app.core.logging import get_logger
from app.intelligence.neural_rerank import _build_doc_text

logger = get_logger(__name__)

VOYAGE_RERANK_URL = "https://api.voyageai.com/v1/rerank"


class RerankUnavailable(RuntimeError):
    pass


def _rerank_sync(query: str, documents: list[str], *, top_k: int) -> list[int]:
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
                timeout=30,
            )
        except httpx.HTTPError as exc:
            last_error = exc
        else:
            if resp.status_code == 200:
                data = resp.json()
                return [int(item["index"]) for item in data["data"]]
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
) -> list[str]:
    """Return ordered candidate keys (hit_id/symbol_id/chunk_id) best-first."""
    if not candidates:
        return []
    if not settings.voyage_api_key:
        raise RerankUnavailable("VOYAGE_API_KEY is not configured")

    key_order: list[str] = []
    documents: list[str] = []
    for i, row in enumerate(candidates):
        key_order.append(str(row.get("hit_id") or row.get("symbol_id") or row.get("chunk_id") or i))
        documents.append(_build_doc_text(row))

    indices = await asyncio.to_thread(_rerank_sync, query, documents, top_k=top_k)
    return [key_order[i] for i in indices if 0 <= i < len(key_order)]
