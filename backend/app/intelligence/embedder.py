from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, Protocol

import httpx
from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

DEFAULT_EMBED_MODEL = "jinaai/jina-embeddings-v2-base-code"
LEGACY_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
VOYAGE_EMBED_URL = "https://api.voyageai.com/v1/embeddings"

MODEL_DIMENSIONS: dict[str, int] = {
    LEGACY_EMBED_MODEL: 384,
    "jinaai/jina-embeddings-v2-base-en": 768,
    DEFAULT_EMBED_MODEL: 768,
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-base-en-v1.5": 768,
    "voyage-code-4": 1024,
}

BODY_SNIPPET_MAX_LEN = 1800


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


class VoyageEmbedder:
    def __init__(
        self,
        model_name: str,
        *,
        api_key: str,
        output_dimension: int,
        input_type: Literal["document", "query"],
    ) -> None:
        self._model_name = model_name
        self._api_key = api_key
        self._output_dimension = output_dimension
        self._input_type = input_type

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        last_error: Exception | None = None
        for attempt in range(settings.voyage_retry_max):
            try:
                resp = httpx.post(
                    VOYAGE_EMBED_URL,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "input": texts,
                        "model": self._model_name,
                        "input_type": self._input_type,
                        "output_dimension": self._output_dimension,
                    },
                    timeout=60,
                )
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if resp.status_code == 200:
                    data = resp.json()
                    return [item["embedding"] for item in data["data"]]
                last_error = RuntimeError(
                    f"Voyage embeddings request failed: {resp.status_code} {resp.text[:500]}"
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
        logger.error("voyage_embedder.failed", model=self._model_name, error=str(last_error))
        raise EmbeddingUnavailable(f"Voyage embedding request failed: {last_error}")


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


@lru_cache(maxsize=2)
def get_embedder_state(purpose: Literal["document", "query"] = "document") -> EmbedderState:
    model_name = get_embed_model()
    if model_name.startswith("voyage-") and not settings.voyage_api_key:
        logger.warning(
            "embedder.voyage_unconfigured_fallback",
            requested_model=model_name,
            fallback_model=DEFAULT_EMBED_MODEL,
        )
        model_name = DEFAULT_EMBED_MODEL
    dimension = get_embed_dimension(model_name)
    try:
        if model_name.startswith("voyage-"):
            embedder: EmbedderProtocol = VoyageEmbedder(
                model_name,
                api_key=settings.voyage_api_key,
                output_dimension=settings.voyage_embed_output_dimension,
                input_type=purpose,
            )
        else:
            embedder = FastEmbedder(model_name)
        logger.info("embedder.initialized", model=model_name, dimension=dimension, purpose=purpose)
        return EmbedderState(embedder=embedder, model_name=model_name, dimension=dimension)
    except Exception as exc:
        logger.error("embedder.unavailable", model=model_name, error=str(exc))
        raise EmbeddingUnavailable(f"Embedding model unavailable: {model_name}") from exc


@lru_cache(maxsize=2)
def get_connector_embedder_state(purpose: Literal["document", "query"] = "document") -> EmbedderState:
    model_name = DEFAULT_EMBED_MODEL
    dimension = get_embed_dimension(model_name)
    try:
        embedder = FastEmbedder(model_name)
        logger.info("connector_embedder.initialized", model=model_name, dimension=dimension, purpose=purpose)
        return EmbedderState(embedder=embedder, model_name=model_name, dimension=dimension)
    except Exception as exc:
        logger.error("connector_embedder.unavailable", model=model_name, error=str(exc))
        raise EmbeddingUnavailable(f"Embedding model unavailable: {model_name}") from exc


def get_connector_embed_dimension() -> int:
    return get_connector_embedder_state().dimension


def get_effective_embed_model() -> str:
    return get_embedder_state().model_name


def get_effective_embed_dimension() -> int:
    return get_embedder_state().dimension


async def embed_texts_async(
    texts: list[str],
    *,
    batch_size: int | None = None,
    purpose: Literal["document", "query"] = "document",
) -> list[list[float]]:
    """Embed texts in small micro-batches to bound peak memory."""
    if not texts:
        return []
    embedder = get_embedder_state(purpose).embedder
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


_QUERY_EMBED_CACHE: dict[str, list[float]] = {}


async def embed_query_cached(query: str) -> list[float]:
    """Cache normalized query embeddings for the request lifetime / process."""
    key = " ".join((query or "").split()).lower()
    if key in _QUERY_EMBED_CACHE:
        return _QUERY_EMBED_CACHE[key]
    vectors = await embed_texts_async([query], purpose="query")
    if vectors:
        _QUERY_EMBED_CACHE[key] = vectors[0]
        if len(_QUERY_EMBED_CACHE) > 2048:
            _QUERY_EMBED_CACHE.pop(next(iter(_QUERY_EMBED_CACHE)))
        return vectors[0]
    return []


async def embed_connector_texts_async(
    texts: list[str],
    *,
    batch_size: int | None = None,
    purpose: Literal["document", "query"] = "document",
) -> list[list[float]]:
    if not texts:
        return []
    embedder = get_connector_embedder_state(purpose).embedder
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
            logger.info("connector_embedder.micro_batch", done=done, total=total)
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
    language: str | None = None,
    file_role: str | None = None,
    repository: str | None = None,
    revision: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
    enclosing_symbols: list[str] | None = None,
    imports: list[str] | None = None,
) -> str:
    """Build contextual embed text (Voyage code-4 document semantics friendly)."""
    from app.intelligence.contextual_index import build_contextual_embed_text

    body_parts: list[str] = []
    if docstring:
        body_parts.append(docstring[:300])
    if body_snippet:
        body_parts.append(body_snippet[:BODY_SNIPPET_MAX_LEN])
    if summary:
        body_parts.append(summary[:300])
    body = "\n".join(p for p in body_parts if p)
    return build_contextual_embed_text(
        repository=repository,
        path=(file_path or "").replace("\\", "/"),
        language=language,
        file_role=file_role,
        qualified_symbol=qualified_name,
        signature=signature,
        enclosing_symbols=enclosing_symbols,
        imports=imports,
        revision=revision,
        start_line=start_line,
        end_line=end_line,
        body=body,
    )
