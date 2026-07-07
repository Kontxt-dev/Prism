"""Initialize Qdrant collection for code embeddings.

Collection: prism_code_embeddings
Vector size: configured via EMBEDDING_DIMENSION (default 3072 for gemini-embedding-001)
"""
from __future__ import annotations

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

COLLECTION_NAME = "prism_code_embeddings"


async def ensure_collection() -> bool:
    """Create or recreate the Qdrant collection if dimension mismatches."""
    try:
        from qdrant_client import AsyncQdrantClient
        from qdrant_client.models import Distance, VectorParams

        client = AsyncQdrantClient(url=settings.qdrant_url)
        expected_dim = settings.embedding_dimension

        try:
            info = await client.get_collection(COLLECTION_NAME)
            current_dim = info.config.params.vectors.size  # type: ignore[union-attr]
            if current_dim != expected_dim:
                logger.warning(
                    "qdrant.dimension_mismatch",
                    current=current_dim,
                    expected=expected_dim,
                    action="recreate",
                )
                await client.delete_collection(COLLECTION_NAME)
                await client.create_collection(
                    collection_name=COLLECTION_NAME,
                    vectors_config=VectorParams(size=expected_dim, distance=Distance.COSINE),
                )
                logger.info("qdrant.collection_recreated", name=COLLECTION_NAME, dim=expected_dim)
        except Exception:
            # Collection doesn't exist — create it
            await client.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=VectorParams(size=expected_dim, distance=Distance.COSINE),
            )
            logger.info("qdrant.collection_created", name=COLLECTION_NAME, dim=expected_dim)

        await client.close()
        return True
    except Exception as e:
        logger.warning("qdrant.init_failed", error=str(e))
        return False


async def delete_project_vectors(project_id: str) -> None:
    """Remove all vectors for a project (called on project delete or full reindex)."""
    try:
        from qdrant_client import AsyncQdrantClient
        from qdrant_client.models import Filter, FieldCondition, MatchValue

        client = AsyncQdrantClient(url=settings.qdrant_url)
        await client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=Filter(
                must=[FieldCondition(key="project_id", match=MatchValue(value=project_id))]
            ),
        )
        logger.info("qdrant.project_vectors_deleted", project_id=project_id)
        await client.close()
    except Exception as e:
        logger.warning("qdrant.delete_failed", project_id=project_id, error=str(e))


async def delete_file_vectors(project_id: str, path: str) -> None:
    """Remove all vectors for a specific file (called on file change)."""
    try:
        from qdrant_client import AsyncQdrantClient
        from qdrant_client.models import Filter, FieldCondition, MatchValue

        client = AsyncQdrantClient(url=settings.qdrant_url)
        await client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=Filter(
                must=[
                    FieldCondition(key="project_id", match=MatchValue(value=project_id)),
                    FieldCondition(key="path", match=MatchValue(value=path)),
                ]
            ),
        )
        await client.close()
    except Exception as e:
        logger.warning("qdrant.file_delete_failed", project_id=project_id, path=path, error=str(e))
