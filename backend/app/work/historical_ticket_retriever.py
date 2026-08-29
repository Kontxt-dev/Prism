from __future__ import annotations



from typing import Any

from uuid import UUID



from sqlalchemy.ext.asyncio import AsyncSession



from app.intelligence.dependencies import get_intelligence_repository, get_intelligence_store

from app.intelligence.embedder import embed_connector_query_async

from app.infrastructure.qdrant_client import get_connector_vector_store

from app.repositories.work_repository import ContextRelationRepository, WorkEntityRepository

from app.work.ticket_pattern_cache import TicketPatternCache

from app.work.work_intelligence_repository import WorkIntelligenceRepository





class HistoricalTicketRetriever:

    """Find similar past tickets and inherit their confirmed code targets."""



    def __init__(self, session: AsyncSession) -> None:

        self._session = session

        self._entities = WorkEntityRepository(session)

        self._context_relations = ContextRelationRepository(session)

        self._intelligence = get_intelligence_repository()

        self._work_index = WorkIntelligenceRepository(get_intelligence_store())

        self._pattern_cache = TicketPatternCache(get_intelligence_store())



    async def find_similar_tickets(

        self,

        project_id: UUID,

        *,

        query_text: str,

        exclude_entity_id: UUID | None = None,

        limit: int = 5,

    ) -> list[dict[str, Any]]:

        if not query_text.strip():

            return []



        pid = str(project_id)

        scores: dict[str, float] = {}



        for rank, row in enumerate(

            self._work_index.search_fts_for_project(pid, query_text, limit=limit * 3),

            start=1,

        ):

            eid = row.get("entity_id") or ""

            if eid:

                scores[eid] = max(scores.get(eid, 0), 0.75 - (rank - 1) * 0.04)



        vector_store = get_connector_vector_store()

        if vector_store is not None:

            query_vector = await embed_connector_query_async(query_text)

            vectors = [query_vector] if query_vector else []

            if vectors and vectors[0]:

                hits = vector_store.search(

                    project_id=project_id,

                    query_vector=vectors[0],

                    limit=limit * 3,

                    doc_type="work_chunk",

                )

                if not hits:

                    hits = vector_store.search(

                        project_id=project_id,

                        query_vector=vectors[0],

                        limit=limit * 3,

                    )

                for _rank, (chunk_id, q_score) in enumerate(hits, start=1):

                    entity_id = self._entity_id_from_chunk(chunk_id, pid)

                    if entity_id:

                        boost = min(0.92, max(0.55, float(q_score)))

                        scores[entity_id] = max(scores.get(entity_id, 0), boost)



        if not scores:

            return []



        entity_ids = [UUID(eid) for eid in scores if eid]

        entities = await self._entities.get_by_ids(entity_ids)

        results: list[dict[str, Any]] = []

        for entity in entities:

            if entity.entity_type != "work_item":

                continue

            if exclude_entity_id and entity.id == exclude_entity_id:

                continue

            meta = entity.metadata_json or {}

            results.append(

                {

                    "entity_id": str(entity.id),

                    "issue_key": meta.get("issue_key"),

                    "title": entity.title,

                    "similarity": scores.get(str(entity.id), 0.5),

                }

            )



        return sorted(results, key=lambda r: r["similarity"], reverse=True)[:limit]



    async def inherit_code_targets(

        self,

        project_id: UUID,

        similar_tickets: list[dict[str, Any]],

        *,

        query_text: str = "",

        limit: int = 8,

    ) -> list[dict[str, Any]]:

        inherited: list[dict[str, Any]] = []

        pid = str(project_id)

        seen: set[str] = set()



        if query_text.strip():

            for row in self._pattern_cache.lookup(pid, query_text, limit=limit):

                key = f"{row['to_target_type']}:{row['to_target_id']}"

                if key in seen:

                    continue

                seen.add(key)

                target = await self._resolve_target(

                    pid,

                    row["to_target_type"],

                    row["to_target_id"],

                    confidence=float(row.get("confidence") or 0.7),

                    evidence={

                        "source": "pattern_cache",

                        "hit_count": row.get("hit_count"),

                        "cache_source": row.get("source"),

                    },

                )

                if target:

                    inherited.append(target)

                    if len(inherited) >= limit:

                        return sorted(inherited, key=lambda t: t["confidence"], reverse=True)



        for ticket in similar_tickets:

            entity_id = ticket.get("entity_id")

            if not entity_id:

                continue

            similarity = float(ticket.get("similarity") or 0.5)

            relations = await self._context_relations.list_for_entity(

                UUID(entity_id), min_confidence=0.55

            )

            for rel in relations:

                if rel.user_rejected:

                    continue

                if rel.to_target_type not in {"code_symbol", "code_file"}:

                    continue

                min_conf = 0.6 if rel.user_confirmed else 0.7

                if rel.confidence < min_conf:

                    continue

                key = f"{rel.to_target_type}:{rel.to_target_id}"

                if key in seen:

                    continue

                seen.add(key)



                confidence = rel.confidence

                if rel.user_confirmed:

                    confidence = min(1.0, confidence + 0.1)

                confidence = min(0.95, confidence * (0.7 + similarity * 0.3))



                target = await self._resolve_target(

                    pid,

                    rel.to_target_type,

                    rel.to_target_id,

                    confidence=confidence,

                    evidence={

                        "inherited_from_issue": ticket.get("issue_key"),

                        "inherited_from_entity": entity_id,

                        "original_source": rel.source,

                        "ticket_similarity": similarity,

                        "user_confirmed": rel.user_confirmed,

                    },

                )

                if not target:

                    continue

                inherited.append(target)

                if len(inherited) >= limit:

                    return sorted(inherited, key=lambda t: t["confidence"], reverse=True)



        return sorted(inherited, key=lambda t: t["confidence"], reverse=True)



    async def _resolve_target(

        self,

        project_id: str,

        target_type: str,

        target_id: str,

        *,

        confidence: float,

        evidence: dict[str, Any],

    ) -> dict[str, Any] | None:

        target: dict[str, Any] = {

            "confidence": confidence,

            "source": "historical_ticket",

            "evidence": evidence,

        }

        if target_type == "code_symbol":

            symbol = self._intelligence.get_symbol(project_id, target_id)

            if not symbol:

                return None

            target.update(

                {

                    "symbol_id": target_id,

                    "qualified_name": symbol.get("qualified_name"),

                    "file_path": symbol.get("file_path"),

                    "start_line": symbol.get("start_line"),

                    "end_line": symbol.get("end_line"),

                    "pattern_type": "historical_ticket",

                }

            )

        else:

            target.update(

                {

                    "file_path": target_id,

                    "pattern_type": "historical_ticket",

                }

            )

        return target



    def _entity_id_from_chunk(self, chunk_id: str, project_id: str) -> str | None:

        row = get_intelligence_store().fetchone(

            "SELECT entity_id FROM work_chunks WHERE chunk_id = ? AND project_id = ?",

            (chunk_id, project_id),

        )

        return str(row["entity_id"]) if row else None


