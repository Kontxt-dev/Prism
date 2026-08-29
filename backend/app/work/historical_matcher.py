"""Historical ticket matcher for finding similar resolved work items."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.work_entity import WorkEntity
from app.intelligence.embedder import embed_connector_query_async
from app.infrastructure.qdrant_client import get_connector_vector_store
from app.repositories.work_repository import WorkEntityRepository

logger = get_logger(__name__)

_RESOLVED_STATUSES = {"done", "resolved", "closed", "complete", "completed"}


class HistoricalMatcher:
    """Find similar resolved tickets for RAG4Tickets pattern."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._entities = WorkEntityRepository(session)

    async def find_similar_resolved(
        self,
        entity: WorkEntity,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Find similar resolved work items.
        
        Args:
            entity: Current work entity to find matches for
            limit: Maximum number of similar items to return
            
        Returns:
            List of dicts with keys:
            - entity: Similar work entity
            - score: Similarity score
            - pr_urls: List of PR URLs from GitHub relations
            - resolution_summary: Summary of how it was resolved
        """
        # Build query from title + requirements
        query_parts = [entity.title or ""]
        derived = entity.body_derived_json or {}
        requirements = derived.get("requirements", [])
        if requirements:
            query_parts.extend(requirements[:3])  # Top 3 requirements
        
        query_text = " ".join(query_parts)
        if not query_text.strip():
            return []
        
        # Embed query
        query_vector = await embed_connector_query_async(query_text)
        if not query_vector:
            return []
        vectors = [query_vector]

        vector_store = get_connector_vector_store()
        if not vector_store:
            return []
        
        # Search for resolved work items
        hits = vector_store.search(
            project_id=entity.project_id,
            query_vector=vectors[0],
            limit=limit * 3,  # Get more candidates to filter
            doc_type="work_chunk",
        )
        
        # Extract entity IDs and filter to resolved
        entity_ids: set[UUID] = set()
        for chunk_id, score in hits:
            # Chunk ID format: "{project_id}:{entity_id}:{chunk_idx}"
            parts = chunk_id.split(":")
            if len(parts) >= 2:
                try:
                    entity_ids.add(UUID(parts[1]))
                except ValueError:
                    continue
        
        if not entity_ids:
            return []
        
        # Load entities
        entities = await self._entities.get_by_ids(list(entity_ids))
        
        # Filter to resolved and exclude current entity
        resolved: list[tuple[WorkEntity, float]] = []
        for ent in entities:
            if ent.id == entity.id:
                continue
            status = (ent.status or "").lower()
            if status in _RESOLVED_STATUSES:
                matching_scores = [
                    s for cid, s in hits if len(cid.split(":")) >= 2 and cid.split(":")[1] == str(ent.id)
                ]
                if not matching_scores:
                    continue
                score = max(matching_scores)
                resolved.append((ent, score))

        # Sort by score and take top N
        resolved.sort(key=lambda x: x[1], reverse=True)
        resolved = resolved[:limit]

        # Build result with PR links
        results: list[dict[str, Any]] = []
        for ent, score in resolved:
            # Extract PR URLs from metadata
            metadata = ent.metadata_json or {}
            pr_urls = metadata.get("pr_urls", [])

            # Generate resolution summary from derived data
            derived_ent = ent.body_derived_json or {}
            decisions = derived_ent.get("technical_decisions") or derived_ent.get("decisions") or []
            resolution_summary = decisions[0] if decisions else "Resolved"

            results.append({
                "entity": {
                    "id": str(ent.id),
                    "work_key": metadata.get("issue_key") or ent.external_id,
                    "title": ent.title,
                    "status": ent.status,
                    "url": ent.external_url,
                },
                "score": score,
                "pr_urls": pr_urls[:2],  # Top 2 PRs
                "resolution_summary": resolution_summary,
            })

        return results
