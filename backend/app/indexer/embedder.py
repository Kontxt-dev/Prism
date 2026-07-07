"""Code embedder — generates vector embeddings for code chunks and stores them in Qdrant.

Production strategy:
  1. Each file is split into ~2000-char chunks (see chunker.py).
  2. Chunks are grouped into micro-batches (default 5 per API call).
  3. Up to 20 micro-batches are embedded in parallel (asyncio.Semaphore).
  4. Results are bulk-upserted to Qdrant in batches of 100 points.

This gives high throughput without hammering the Gemini API rate limits.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING

from app.config import settings
from app.core.logging import get_logger
from app.indexer.init_qdrant import COLLECTION_NAME

if TYPE_CHECKING:
    from app.indexer.chunker import Chunk

logger = get_logger(__name__)

# Module-level semaphore shared across all embed calls in a process
_embed_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _embed_semaphore
    if _embed_semaphore is None:
        _embed_semaphore = asyncio.Semaphore(settings.indexer_embedding_concurrency)
    return _embed_semaphore


async def embed_chunks(
    project_id: str,
    chunks: list["Chunk"],
    content_hash: str,
) -> int:
    """Embed all chunks for a file and upsert into Qdrant.

    Returns the number of points successfully stored.
    """
    if not settings.google_api_key or not chunks:
        return 0

    batch_size = settings.indexer_embedding_batch_size
    micro_batches = [chunks[i : i + batch_size] for i in range(0, len(chunks), batch_size)]

    sem = _get_semaphore()
    tasks = [_embed_micro_batch(sem, project_id, batch, content_hash) for batch in micro_batches]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    total = 0
    for r in results:
        if isinstance(r, int):
            total += r
        elif isinstance(r, Exception):
            logger.warning("embedder.batch_error", error=str(r))

    return total


async def _embed_micro_batch(
    sem: asyncio.Semaphore,
    project_id: str,
    batch: list["Chunk"],
    content_hash: str,
) -> int:
    """Embed one micro-batch of chunks and upsert to Qdrant."""
    async with sem:
        texts = [c.text for c in batch]
        vectors = await _embed_call(texts)
        if not vectors or len(vectors) != len(batch):
            return 0

        try:
            from qdrant_client import AsyncQdrantClient
            from qdrant_client.models import PointStruct

            points = [
                PointStruct(
                    id=str(uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"{project_id}:{chunk.path}:{chunk.chunk_index}:{content_hash}",
                    )),
                    vector=vector,
                    payload={
                        "project_id": project_id,
                        "path": chunk.path,
                        "language": chunk.language or "",
                        "symbol_name": chunk.symbol_name or "",
                        "start_line": chunk.start_line,
                        "end_line": chunk.end_line,
                        "chunk_index": chunk.chunk_index,
                        "total_chunks": chunk.total_chunks,
                        "content_hash": content_hash,
                        "char_count": chunk.char_count,
                        "text_preview": chunk.text[:300],
                    },
                )
                for chunk, vector in zip(batch, vectors)
            ]

            client = AsyncQdrantClient(url=settings.qdrant_url)
            upsert_batch = settings.indexer_qdrant_upsert_batch
            stored = 0
            for i in range(0, len(points), upsert_batch):
                batch_points = points[i : i + upsert_batch]
                await client.upsert(collection_name=COLLECTION_NAME, points=batch_points)
                stored += len(batch_points)
            await client.close()
            return stored

        except Exception as e:
            logger.warning(
                "embedder.qdrant_error",
                project_id=project_id,
                path=batch[0].path if batch else "",
                error=str(e),
            )
            return 0


async def _embed_call(texts: list[str]) -> list[list[float]] | None:
    """Call LiteLLM embedding API for a list of texts."""
    if not texts:
        return None
    try:
        import litellm

        response = await litellm.aembedding(
            model=settings.embedding_model,
            input=texts,
            api_key=settings.google_api_key,
        )
        return [item["embedding"] for item in response.data]
    except Exception as e:
        logger.warning("embedder.llm_error", count=len(texts), error=str(e))
        return None


async def search_similar(
    project_id: str,
    query_text: str,
    limit: int = 10,
) -> list[dict]:
    """Search Qdrant for chunks similar to query_text within a project."""
    if not settings.google_api_key:
        return []

    try:
        from qdrant_client import AsyncQdrantClient
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        vectors = await _embed_call([query_text])
        if not vectors:
            return []

        client = AsyncQdrantClient(url=settings.qdrant_url)
        results = await client.search(
            collection_name=COLLECTION_NAME,
            query_vector=vectors[0],
            query_filter=Filter(
                must=[FieldCondition(key="project_id", match=MatchValue(value=project_id))]
            ),
            limit=limit,
            with_payload=True,
        )
        await client.close()

        return [{**hit.payload, "score": hit.score} for hit in results if hit.payload]
    except Exception as e:
        logger.warning("embedder.search_error", project_id=project_id, error=str(e))
        return []
