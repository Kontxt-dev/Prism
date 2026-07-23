from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

DEFAULT_EMBED_MODEL = "jinaai/jina-embeddings-v2-base-code"
LEGACY_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

MODEL_DIMENSIONS: dict[str, int] = {
    LEGACY_EMBED_MODEL: 384,
    "jinaai/jina-embeddings-v2-base-en": 768,
    DEFAULT_EMBED_MODEL: 768,
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
}

BODY_SNIPPET_MAX_LEN = 500


def get_embed_model() -> str:
    return (settings.embed_model or DEFAULT_EMBED_MODEL).strip()


def get_embed_dimension(model: str | None = None) -> int:
    name = model or get_embed_model()
    return MODEL_DIMENSIONS.get(name, 768)



EMBED_MODEL = DEFAULT_EMBED_MODEL  # documented default; runtime uses get_embed_model()


class EmbedderProtocol(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedder:
    def __init__(self, model_name: str) -> None:
        from fastembed import TextEmbedding

        self._model_name = model_name
        self._model = TextEmbedding(model_name=model_name)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = list(self._model.embed(texts))
        return [vector.tolist() for vector in vectors]


class NullEmbedder:
    def __init__(self, dimension: int) -> None:
        self._dimension = dimension

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * self._dimension for _ in texts]


class EmbeddingUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class EmbedderState:
    embedder: EmbedderProtocol
    model_name: str
    dimension: int


@lru_cache(maxsize=1)
def get_embedder_state() -> EmbedderState:
    model_name = get_embed_model()
    dimension = get_embed_dimension(model_name)
    try:
        embedder = FastEmbedder(model_name)
        logger.info("embedder.initialized", model=model_name, dimension=dimension)
        return EmbedderState(embedder=embedder, model_name=model_name, dimension=dimension)
    except Exception as exc:
        logger.error("embedder.unavailable", model=model_name, error=str(exc))
        raise EmbeddingUnavailable(f"Embedding model unavailable: {model_name}") from exc


def get_effective_embed_model() -> str:
    return get_embedder_state().model_name


def get_effective_embed_dimension() -> int:
    return get_embedder_state().dimension


async def embed_texts_async(
    texts: list[str],
    *,
    batch_size: int | None = None,
) -> list[list[float]]:
    """Embed texts in small micro-batches to bound peak memory."""
    if not texts:
        return []
    embedder = get_embedder_state().embedder
    size = max(1, batch_size or settings.enrich_embed_micro_batch)
    if len(texts) <= size:
        return await asyncio.to_thread(embedder.embed_texts, texts)

    out: list[list[float]] = []
    total = len(texts)
    for start in range(0, total, size):
        chunk = texts[start : start + size]
        vectors = await asyncio.to_thread(embedder.embed_texts, chunk)
        out.extend(vectors)
        done = min(start + size, total)
        if done < total:
            logger.info("embedder.micro_batch", done=done, total=total)
    return out


@lru_cache(maxsize=1)
def get_chat_memory_embedder_state() -> EmbedderState:
    """Separate embedder for conversational chat-memory text (general English,
    not code) — kept independent from the code-search embedder singleton so the
    two can run different models/dimensions concurrently."""
    model_name = (settings.chat_memory_embed_model or "BAAI/bge-small-en-v1.5").strip()
    dimension = get_embed_dimension(model_name)
    try:
        embedder = FastEmbedder(model_name)
        logger.info("chat_memory_embedder.initialized", model=model_name, dimension=dimension)
        return EmbedderState(embedder=embedder, model_name=model_name, dimension=dimension)
    except Exception as exc:
        logger.error("chat_memory_embedder.unavailable", model=model_name, error=str(exc))
        raise EmbeddingUnavailable(f"Embedding model unavailable: {model_name}") from exc


def get_chat_memory_embed_dimension() -> int:
    return get_chat_memory_embedder_state().dimension


async def embed_chat_memory_texts_async(
    texts: list[str],
    *,
    batch_size: int | None = None,
) -> list[list[float]]:
    """Embed texts with the chat-memory embedder, in small micro-batches."""
    if not texts:
        return []
    embedder = get_chat_memory_embedder_state().embedder
    size = max(1, batch_size or settings.enrich_embed_micro_batch)
    if len(texts) <= size:
        return await asyncio.to_thread(embedder.embed_texts, texts)

    out: list[list[float]] = []
    total = len(texts)
    for start in range(0, total, size):
        chunk = texts[start : start + size]
        vectors = await asyncio.to_thread(embedder.embed_texts, chunk)
        out.extend(vectors)
    return out


def build_embed_text(
    *,
    qualified_name: str,
    signature: str | None,
    docstring: str | None = None,
    summary: str | None = None,
    file_path: str | None = None,
    body_snippet: str | None = None,
) -> str:
    parts: list[str] = []
    if file_path:
        parts.append(file_path.replace("\\", "/"))
    parts.append(qualified_name)
    if signature:
        parts.append(signature)
    if docstring:
        parts.append(docstring[:300])
    if body_snippet:
        parts.append(body_snippet[:BODY_SNIPPET_MAX_LEN])
    if summary:
        parts.append(summary[:300])
    return " | ".join(p for p in parts if p)
