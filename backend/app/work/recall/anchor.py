from __future__ import annotations

import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError, AnchorAmbiguousError
from app.db.models.work_entity import WorkEntity
from app.intelligence.dependencies import get_intelligence_store
from app.intelligence.embedder import embed_connector_query_async
from app.infrastructure.qdrant_client import get_connector_vector_store
from app.repositories.work_repository import WorkEntityRepository
from app.work.adapters.jira.normalizer import JiraNormalizer
from app.work.work_intelligence_repository import WorkIntelligenceRepository

_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b", re.IGNORECASE)
_IN_PROGRESS_STATUSES = {"in progress", "doing", "active", "open", "in review"}
_FTS_STOPWORDS = {
    "what", "does", "did", "do", "the", "say", "says", "said", "this", "that",
    "these", "those", "and", "for", "with", "about", "how", "why", "where",
    "when", "who", "which", "you", "your", "our", "are", "was", "were",
    "have", "has", "had", "can", "could", "would", "should", "will", "please",
    "tell", "explain", "describe", "show", "give", "not", "any", "all",
    # Meta-words describing *where* content lives, not *what* it's about.
    # They're needed by _looks_like_work_query() to detect a work-related
    # question at all, but once past that gate they actively hurt content
    # search — e.g. a short/near-empty page literally titled "New doc" can
    # outscore genuinely relevant, content-rich pages purely because "doc"
    # is a rare-enough term that a tiny document's higher term-density wins
    # under length-normalized relevance scoring.
    "notion", "doc", "docs", "document", "documents", "wiki", "confluence",
    "page", "pages", "runbook",
}


class AnchorResolver:
    def __init__(self, session: AsyncSession) -> None:
        self._entities = WorkEntityRepository(session)
        self._work_index = WorkIntelligenceRepository(get_intelligence_store())

    async def resolve(
        self,
        project_id: UUID,
        *,
        work_key: str | None = None,
        message: str | None = None,
        viewer_jira_account_id: str | None = None,
        confidence_threshold: float = 0.0,
    ) -> tuple[WorkEntity, float]:
        """Resolve a work entity from key or message.
        
        Returns:
            Tuple of (entity, confidence_score)
            
        Raises:
            AnchorAmbiguousError: If confidence below threshold and multiple candidates
            NotFoundError: If no work item found
        """
        if work_key:
            # Don't uppercase Notion IDs — only normalize Jira keys.
            lookup_key = work_key
            if not work_key.lower().startswith("notion:") and re.match(
                r"^[A-Za-z][A-Za-z0-9]+-\d+$", work_key
            ):
                lookup_key = work_key.upper()
            entity = await self._entities.get_by_key(project_id, lookup_key)
            if entity is None:
                raise NotFoundError("WorkItem", work_key)
            return entity, 1.0  # Explicit key = perfect confidence

        if message and message.strip():
            resolved, score, candidates = await self._resolve_from_message(
                project_id,
                message.strip(),
                viewer_jira_account_id=viewer_jira_account_id,
                return_candidates=True,
            )
            if resolved is not None:
                # Check confidence threshold
                if score < confidence_threshold:
                    # Format candidates for error message
                    def _key(ent: WorkEntity) -> str:
                        return (ent.metadata_json or {}).get("issue_key") or ent.external_id

                    candidate_list = [
                        {
                            "work_key": _key(c),
                            "title": c.title,
                            "score": s,
                        }
                        for c, s in candidates[:3]
                    ]
                    raise AnchorAmbiguousError(
                        f"Multiple matches found (best confidence: {score:.2f}). "
                        f"Please specify which one: {', '.join(c['work_key'] for c in candidate_list)}",
                        candidates=candidate_list,
                    )
                return resolved, score

        # Fallback
        entity = await self._fallback_recent_in_progress(project_id)
        return entity, 0.3  # Low confidence for fallback

    async def _resolve_from_message(
        self,
        project_id: UUID,
        message: str,
        *,
        viewer_jira_account_id: str | None,
        return_candidates: bool = False,
    ) -> WorkEntity | None | tuple[WorkEntity | None, float, list[tuple[WorkEntity, float]]]:
        for key in JiraNormalizer.extract_issue_keys(message):
            entity = await self._entities.get_by_key(project_id, key.upper())
            if entity is not None:
                if return_candidates:
                    return entity, 1.0, [(entity, 1.0)]
                return entity

        pid = str(project_id)
        scores: dict[str, float] = {}

        fts_query = self._to_fts_query(message)
        if fts_query:
            for rank, row in enumerate(
                self._work_index.search_fts_for_project(pid, fts_query, limit=30),
                start=1,
            ):
                eid = row.get("entity_id") or ""
                if eid:
                    scores[eid] = max(scores.get(eid, 0), 0.55 + max(0, 0.35 - (rank - 1) * 0.02))

        vector_store = get_connector_vector_store()
        if vector_store is not None:
            query_vector = await embed_connector_query_async(message)
            vectors = [query_vector] if query_vector else []
            if vectors and vectors[0]:
                hits = vector_store.search(
                    project_id=project_id,
                    query_vector=vectors[0],
                    limit=25,
                    doc_type="work_chunk",
                )
                if not hits:
                    hits = vector_store.search(
                        project_id=project_id,
                        query_vector=vectors[0],
                        limit=25,
                    )
                for _chunk_id, q_score in hits:
                    entity_id = self._entity_id_from_chunk(_chunk_id, pid)
                    if entity_id:
                        scores[entity_id] = max(
                            scores.get(entity_id, 0),
                            min(0.95, max(0.5, float(q_score))),
                        )

        if not scores:
            fallback = await self._substring_fallback(project_id, message)
            if return_candidates:
                if fallback is None:
                    return None, 0.0, []
                return fallback, 0.4, [(fallback, 0.4)]
            return fallback

        ranked_ids = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:15]
        entities = await self._entities.get_by_ids([UUID(eid) for eid, _ in ranked_ids])
        # "document" entities (Notion pages, Confluence pages) are searched by
        # the same FTS/vector scoring above as tickets — without also
        # accepting them here, a document could score highest and still never
        # be selected, silently falling back to the best-matching ticket
        # instead no matter how well the document actually matches.
        entity_map = {
            str(e.id): e for e in entities if e.entity_type in {"work_item", "document"}
        }

        best_entity: WorkEntity | None = None
        best_score = -1.0
        now = datetime.now(UTC)
        all_scored: list[tuple[WorkEntity, float]] = []

        for eid, base_score in ranked_ids:
            entity = entity_map.get(eid)
            if entity is None:
                continue

            score = base_score
            meta = entity.metadata_json or {}
            status = (entity.status or "").lower()
            if status in _IN_PROGRESS_STATUSES:
                score += 0.08

            if entity.source_updated_at:
                age_days = max(0, (now - entity.source_updated_at).days)
                score += max(0, 0.1 - age_days * 0.01)

            if viewer_jira_account_id:
                assignee_id = meta.get("assignee_account_id") or (
                    (entity.permission_snapshot_json or {}).get("assignee_account_id")
                )
                if assignee_id and assignee_id == viewer_jira_account_id:
                    score += 0.15

            title = (entity.title or "").lower()
            msg_lower = message.lower()
            if title and (title in msg_lower or msg_lower in title):
                score += 0.2

            all_scored.append((entity, score))
            if score > best_score:
                best_score = score
                best_entity = entity

        if return_candidates:
            # Sort by score descending
            all_scored.sort(key=lambda x: x[1], reverse=True)
            return best_entity, best_score, all_scored
        return best_entity

    async def _substring_fallback(self, project_id: UUID, message: str) -> WorkEntity | None:
        lower = message.lower()
        items = await self._entities.list_for_project(
            project_id, entity_type="work_item", limit=100
        )
        items += await self._entities.list_for_project(
            project_id, entity_type="document", limit=100
        )
        for item in items:
            key = (item.metadata_json or {}).get("issue_key", "")
            if key and key.lower() in lower:
                return item
            if item.title and item.title.lower() in lower:
                return item
        return None

    async def _fallback_recent_in_progress(self, project_id: UUID) -> WorkEntity:
        items = await self._entities.list_for_project(
            project_id, entity_type="work_item", limit=50
        )
        if not items:
            raise NotFoundError("WorkItem", "none")

        in_progress = [
            i for i in items if (i.status or "").lower() in _IN_PROGRESS_STATUSES
        ]
        return in_progress[0] if in_progress else items[0]

    def _to_fts_query(self, message: str) -> str:
        tokens = re.findall(r"[A-Za-z0-9_]+", message)
        # Stopwords pass the length>2 filter (e.g. "what", "does", "the",
        # "say") and were swamping the OR query — a message like "what does
        # X notion doc say" matched almost any entity containing "what" or
        # "does", drowning out entities that actually match the distinctive
        # terms ("Alloist", "Architecture", "notion"). Filtering them out
        # keeps the query anchored on words that actually discriminate.
        tokens = [t for t in tokens if len(t) > 2 and t.lower() not in _FTS_STOPWORDS][:12]
        if not tokens:
            return ""
        return " OR ".join(tokens)

    def _entity_id_from_chunk(self, chunk_id: str, project_id: str) -> str | None:
        row = get_intelligence_store().fetchone(
            "SELECT entity_id FROM work_chunks WHERE chunk_id = ? AND project_id = ?",
            (chunk_id, project_id),
        )
        return str(row["entity_id"]) if row else None
