from __future__ import annotations

import asyncio
from functools import lru_cache
from typing import Protocol

from app.core.logging import get_logger

logger = get_logger(__name__)

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBED_DIMENSION = 384


class EmbedderProtocol(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedder:
    def __init__(self) -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=EMBED_MODEL)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = list(self._model.embed(texts))
        return [vector.tolist() for vector in vectors]


class NullEmbedder:
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * EMBED_DIMENSION for _ in texts]


@lru_cache(maxsize=1)
def get_embedder() -> EmbedderProtocol:
    try:
        embedder = FastEmbedder()
        logger.info("embedder.initialized", model=EMBED_MODEL)
        return embedder
    except Exception as exc:
        logger.warning("embedder.fallback_null", error=str(exc))
        return NullEmbedder()


async def embed_texts_async(texts: list[str]) -> list[list[float]]:
    embedder = get_embedder()
    return await asyncio.to_thread(embedder.embed_texts, texts)


def build_embed_text(
    *,
    qualified_name: str,
    signature: str | None,
    docstring: str | None = None,
    summary: str | None = None,
) -> str:
    parts = [qualified_name, signature or ""]
    if docstring:
        parts.append(docstring[:200])
    if summary:
        parts.append(summary[:200])
    return " | ".join(p for p in parts if p)
