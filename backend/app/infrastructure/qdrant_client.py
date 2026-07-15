from __future__ import annotations

from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from app.config import settings
from app.core.logging import get_logger
from app.intelligence.embedder import get_embed_dimension

logger = get_logger(__name__)

COLLECTION = "prism_symbols"


class VectorStore:
    def __init__(self, client: QdrantClient) -> None:
        self._client = client
        self._collection = self._resolve_collection_name()
        self._ensure_collection()

    def _resolve_collection_name(self) -> str:
        dim = get_embed_dimension()
        return f"{COLLECTION}_d{dim}"

    def _ensure_collection(self) -> None:
        dim = get_embed_dimension()
        # Prefer versioned collection; fall back to legacy name if present and dim matches.
        preferred = self._collection
        legacy = COLLECTION
        for name in (preferred, legacy):
            exists = self._client.collection_exists(name)
            if not exists:
                continue
            info = self._client.get_collection(name)
            current_dim = info.config.params.vectors.size
            if current_dim == dim:
                self._collection = name
                return
            logger.warning(
                "qdrant.collection_dimension_mismatch_skip_wipe",
                collection=name,
                current=current_dim,
                expected=dim,
            )
        self._collection = preferred
        self._client.create_collection(
            collection_name=preferred,
            vectors_config=qmodels.VectorParams(size=dim, distance=qmodels.Distance.COSINE),
        )
        logger.info("qdrant.collection_created", collection=preferred, dimension=dim)

    def upsert_vectors(
        self,
        *,
        project_id: UUID,
        points: list[tuple[str, list[float], dict[str, Any]]],
    ) -> None:
        if not points:
            return
        qdrant_points = [
            qmodels.PointStruct(
                id=symbol_id,
                vector=vector,
                payload={"project_id": str(project_id), **payload},
            )
            for symbol_id, vector, payload in points
        ]
        self._client.upsert(collection_name=self._collection, points=qdrant_points)

    def delete_by_symbol_ids(self, symbol_ids: list[str]) -> None:
        if not symbol_ids:
            return
        self._client.delete(
            collection_name=self._collection,
            points_selector=qmodels.PointIdsList(points=symbol_ids),
        )

    def delete_project(self, project_id: UUID) -> None:
        self._client.delete(
            collection_name=self._collection,
            points_selector=qmodels.FilterSelector(
                filter=qmodels.Filter(
                    must=[
                        qmodels.FieldCondition(
                            key="project_id",
                            match=qmodels.MatchValue(value=str(project_id)),
                        )
                    ]
                )
            ),
        )

    def search(
        self,
        *,
        project_id: UUID,
        query_vector: list[float],
        limit: int = 20,
        doc_type: str | None = None,
    ) -> list[tuple[str, float]]:
        must = [
            qmodels.FieldCondition(
                key="project_id",
                match=qmodels.MatchValue(value=str(project_id)),
            )
        ]
        if doc_type:
            must.append(
                qmodels.FieldCondition(
                    key="doc_type",
                    match=qmodels.MatchValue(value=doc_type),
                )
            )
        results = self._client.search(
            collection_name=self._collection,
            query_vector=query_vector,
            limit=limit,
            query_filter=qmodels.Filter(must=must),
        )
        hits: list[tuple[str, float]] = []
        for hit in results:
            payload = hit.payload or {}
            point_id = str(hit.id)
            symbol_id = payload.get("symbol_id")
            if symbol_id:
                hits.append((str(symbol_id), float(hit.score)))
            else:
                hits.append((point_id, float(hit.score)))
        return hits


_vector_store: VectorStore | None = None


def init_vector_store() -> VectorStore | None:
    global _vector_store
    if not settings.qdrant_enabled:
        _vector_store = None
        return None
    client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)
    _vector_store = VectorStore(client)
    return _vector_store


def get_vector_store() -> VectorStore | None:
    return _vector_store


def close_vector_store() -> None:
    global _vector_store
    _vector_store = None
