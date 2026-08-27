from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import SyncStatus, TimelineEventType, WorkEntityType
from app.core.logging import get_logger
from app.db.models.project_binding import ProjectBinding
from app.db.models.work_entity import WorkEntity
from app.intelligence.dependencies import get_intelligence_store
from app.intelligence.embedder import embed_connector_texts_async
from app.infrastructure.qdrant_client import get_connector_vector_store
from app.repositories.work_repository import (
    EntityTimelineRepository,
    ProjectBindingRepository,
    WorkEntityRepository,
    WorkRelationRepository,
    content_hash,
)
from app.work.adapters.base import NormalizedWorkEntity
from app.work.enricher import WorkEnricher
from app.work.linker.orchestrator import LinkerOrchestrator
from app.work.work_intelligence_repository import WorkIntelligenceRepository

logger = get_logger(__name__)


def _parse_status_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class SyncOrchestrator:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._bindings = ProjectBindingRepository(session)
        self._entities = WorkEntityRepository(session)
        self._work_relations = WorkRelationRepository(session)
        self._timeline = EntityTimelineRepository(session)
        self._enricher = WorkEnricher()
        self._work_index = WorkIntelligenceRepository(get_intelligence_store())

    async def persist_normalized_entities(
        self,
        binding: ProjectBinding,
        normalized: list[NormalizedWorkEntity],
        *,
        reconcile_tombstones: bool = False,
    ) -> int:
        valid_types = {e.value for e in WorkEntityType}
        items = [n for n in normalized if n.entity_type in valid_types]
        if not items:
            # Still a successful sync (just nothing new) — update tracking
            # fields so the binding doesn't look permanently "stuck" on a
            # legitimately-empty incremental diff.
            binding.entity_count = await self._entities.count_for_project(binding.project_id)
            binding.sync_status = SyncStatus.READY.value
            binding.last_synced_at = datetime.now(UTC)
            binding.last_error = None
            await self._session.flush()
            return 0

        comment_map = self._build_comment_map(items)
        entity_id_map: dict[str, UUID] = {}
        changed_count = 0
        seen_external_ids: set[str] = set()

        # Pass 1: persist comments, documents, and other non-work/epic items
        for item in items:
            if item.entity_type in {"work_item", "epic"}:
                continue
            seen_external_ids.add(item.external_id)
            saved, changed, was_new = await self._upsert_raw(binding, item, comments=None)
            entity_id_map[item.external_id] = saved.id
            if changed:
                changed_count += 1
                await self._record_timeline(saved, binding, item, was_new=was_new)
                if item.entity_type in {"comment", "document"}:
                    await self._index_entity(binding, saved)

        # Pass 2: work items + epics with comment-aware enrichment
        for item in items:
            if item.entity_type not in {"work_item", "epic"}:
                continue
            seen_external_ids.add(item.external_id)
            issue_key = (item.metadata_json or {}).get("issue_key") or ""
            batch_comments = comment_map.get(issue_key, [])
            db_comments = await self._load_comment_bodies(binding.project_id, issue_key)
            all_comments = list(dict.fromkeys(batch_comments + db_comments))

            saved, changed, was_new = await self._upsert_raw(
                binding, item, comments=all_comments
            )
            entity_id_map[item.external_id] = saved.id

            if changed:
                changed_count += 1
                await self._record_timeline(saved, binding, item, was_new=was_new)
                await self._record_status_history(binding, saved)
                await self._index_entity(binding, saved)
                await LinkerOrchestrator(self._session).link_entity(saved)
                await self._materialize_derived_entities(binding, saved)

        # Pass 3: relations (after all entities exist)
        for item in items:
            saved_id = entity_id_map.get(item.external_id)
            if saved_id is None:
                continue
            for rel in item.relations:
                await self._upsert_relation(binding, item, saved_id, rel, entity_id_map)

        if reconcile_tombstones:
            tombstoned = await self._tombstone_stale(binding, seen_external_ids)
            changed_count += tombstoned

        binding.entity_count = await self._entities.count_for_project(binding.project_id)
        binding.sync_status = SyncStatus.READY.value
        binding.last_synced_at = datetime.now(UTC)
        binding.last_error = None
        await self._session.flush()
        return changed_count

    async def tombstone_external_id(
        self, binding: ProjectBinding, external_id: str
    ) -> bool:
        entity = await self._entities.get_by_external_id(
            binding.project_id, binding.provider, external_id
        )
        if entity is None:
            return False
        await self._entities.tombstone(entity.id)
        await self._timeline.add_event(
            entity_id=entity.id,
            project_id=binding.project_id,
            event_type=TimelineEventType.ENTITY_TOMBSTONED.value,
            payload_json={"external_id": external_id},
        )
        return True

    def _build_comment_map(self, items: list[NormalizedWorkEntity]) -> dict[str, list[str]]:
        comment_map: dict[str, list[str]] = {}
        for item in items:
            if item.entity_type != "comment" or not item.body_raw:
                continue
            issue_key = (item.metadata_json or {}).get("issue_key") or ""
            if not issue_key:
                continue
            comment_map.setdefault(issue_key, []).append(item.body_raw)
        return comment_map

    async def _load_comment_bodies(self, project_id: UUID, issue_key: str) -> list[str]:
        if not issue_key:
            return []
        parent = await self._entities.get_by_key(project_id, issue_key)
        if parent is None:
            return []
        neighbors = await self._work_relations.list_neighbors(
            parent.id, relation_types=["comment_on"]
        )
        bodies: list[str] = []
        for rel in neighbors:
            other_id = rel.to_entity_id if rel.from_entity_id == parent.id else rel.from_entity_id
            other = await self._entities.get_by_id(other_id)
            if other and other.entity_type == "comment" and other.body_raw:
                bodies.append(other.body_raw)
        return bodies

    async def _upsert_raw(
        self,
        binding: ProjectBinding,
        item: NormalizedWorkEntity,
        *,
        comments: list[str] | None,
    ) -> tuple[WorkEntity, bool, bool]:
        body_for_hash = f"{item.title or ''}\n{item.body_raw or ''}"
        if comments:
            body_for_hash += "\n" + "\n".join(comments)

        entity = WorkEntity(
            project_id=binding.project_id,
            binding_id=binding.id,
            entity_type=item.entity_type,
            provider=item.provider,
            external_id=item.external_id,
            title=item.title,
            body_raw=item.body_raw,
            status=item.status,
            external_url=item.external_url,
            metadata_json=item.metadata_json,
            permission_snapshot_json=item.permission_snapshot_json,
            content_hash=content_hash(body_for_hash),
            source_updated_at=item.source_updated_at,
        )

        if item.entity_type in {"work_item", "epic"}:
            entity.body_derived_json = await self._enricher.enrich(
                title=item.title,
                body_raw=item.body_raw,
                metadata_json=item.metadata_json,
                comments=comments or [],
            )
            # Populate durable resolution summary when status looks resolved.
            status_l = (item.status or "").lower()
            if status_l in {
                "done",
                "resolved",
                "closed",
                "complete",
                "completed",
                "canceled",
                "cancelled",
            }:
                derived = entity.body_derived_json or {}
                decisions = derived.get("decisions") or []
                summary = decisions[0] if decisions else f"Resolved ({item.status})"
                summary_text = str(summary)[:500]
                # Always keep a copy in metadata so older DBs without the column
                # still retain the signal after migration.
                meta = dict(entity.metadata_json or {})
                meta["resolution_summary"] = summary_text
                entity.metadata_json = meta
                try:
                    entity.resolution_summary = summary_text
                except Exception:
                    pass

        existing = await self._entities.get_by_external_id(
            binding.project_id, item.provider, item.external_id
        )
        was_new = existing is None
        saved, changed = await self._entities.upsert_entity(entity)
        return saved, changed, was_new

    async def _record_timeline(
        self,
        saved: WorkEntity,
        binding: ProjectBinding,
        item: NormalizedWorkEntity,
        *,
        was_new: bool,
    ) -> None:
        if item.entity_type == "comment":
            event_type = TimelineEventType.COMMENT_ADDED.value
        elif was_new:
            event_type = TimelineEventType.ENTITY_CREATED.value
        else:
            event_type = TimelineEventType.DESCRIPTION_EDIT.value

        await self._timeline.add_event(
            entity_id=saved.id,
            project_id=binding.project_id,
            event_type=event_type,
            payload_json={"external_id": item.external_id},
            occurred_at=item.source_updated_at,
        )

    async def _record_status_history(self, binding: ProjectBinding, entity: WorkEntity) -> None:
        if entity.entity_type != "work_item":
            return
        history = (entity.metadata_json or {}).get("status_history") or []
        for entry in history[-5:]:
            await self._timeline.add_event(
                entity_id=entity.id,
                project_id=binding.project_id,
                event_type=TimelineEventType.STATUS_CHANGE.value,
                payload_json={
                    "from": entry.get("from"),
                    "to": entry.get("to"),
                    "author": entry.get("author"),
                },
                occurred_at=_parse_status_at(entry.get("at")),
            )

    async def _upsert_relation(
        self,
        binding: ProjectBinding,
        item: NormalizedWorkEntity,
        saved_id: UUID,
        rel: dict[str, Any],
        entity_id_map: dict[str, UUID],
    ) -> None:
        target_ext = rel.get("target_external_id")
        if not target_ext:
            return
        to_entity = await self._entities.get_by_external_id(
            binding.project_id, item.provider, target_ext
        )
        to_id = to_entity.id if to_entity else entity_id_map.get(target_ext)
        if to_id is None:
            return

        rel_type = rel.get("relation_type", "relates_to")
        if rel_type == "comment_on":
            from_id, to_entity_id = saved_id, to_id
        elif rel_type == "parent_of":
            from_id, to_entity_id = to_id, saved_id
        else:
            from_id, to_entity_id = saved_id, to_id

        await self._work_relations.upsert_relation(
            project_id=binding.project_id,
            from_entity_id=from_id,
            to_entity_id=to_entity_id,
            relation_type=rel_type,
            confidence=float(rel.get("confidence", 1.0)),
            source=rel.get("source", "explicit"),
            evidence_json=rel.get("evidence"),
        )

    async def _materialize_derived_entities(
        self, binding: ProjectBinding, parent: WorkEntity
    ) -> None:
        """Persist requirements/decisions/constraints as first-class work entities."""
        derived = parent.body_derived_json or {}
        issue_key = (parent.metadata_json or {}).get("issue_key") or parent.external_id
        mappings = [
            ("requirement", derived.get("requirements") or []),
            ("decision", derived.get("decisions") or []),
            ("constraint", derived.get("constraints") or []),
        ]
        for entity_type, values in mappings:
            for idx, text in enumerate(values[:10]):
                if not str(text).strip():
                    continue
                ext_id = f"{parent.external_id}:{entity_type}:{idx}"
                child = NormalizedWorkEntity(
                    entity_type=entity_type,
                    provider=parent.provider,
                    external_id=ext_id,
                    title=str(text)[:120],
                    body_raw=str(text),
                    status=parent.status,
                    external_url=parent.external_url,
                    metadata_json={
                        "parent_issue_key": issue_key,
                        "derived_from": parent.external_id,
                    },
                    permission_snapshot_json=parent.permission_snapshot_json,
                    source_updated_at=parent.source_updated_at,
                    relations=[
                        {
                            "relation_type": "specified_in"
                            if entity_type == "requirement"
                            else "decided_in"
                            if entity_type == "decision"
                            else "relates_to",
                            "target_external_id": parent.external_id,
                            "confidence": 0.95,
                            "source": "enrichment",
                        }
                    ],
                )
                saved, _, _ = await self._upsert_raw(binding, child, comments=None)
                for rel in child.relations:
                    await self._upsert_relation(
                        binding, child, saved.id, rel, {parent.external_id: parent.id}
                    )

    async def _tombstone_stale(
        self, binding: ProjectBinding, seen_external_ids: set[str]
    ) -> int:
        all_entities = await self._entities.list_for_project(binding.project_id, limit=5000)
        count = 0
        for entity in all_entities:
            if entity.binding_id != binding.id:
                continue
            if entity.external_id in seen_external_ids:
                continue
            await self._entities.tombstone(entity.id)
            await self._timeline.add_event(
                entity_id=entity.id,
                project_id=binding.project_id,
                event_type=TimelineEventType.ENTITY_TOMBSTONED.value,
                payload_json={"external_id": entity.external_id, "reason": "not_in_sync"},
            )
            count += 1
        return count

    async def _index_entity(self, binding: ProjectBinding, entity: WorkEntity) -> None:
        pid = str(binding.project_id)
        eid = str(entity.id)
        derived = entity.body_derived_json or {}
        self._work_index.upsert_entity_fts(
            project_id=pid,
            entity_id=eid,
            entity_external_id=entity.external_id,
            title=entity.title,
            body=entity.body_raw,
            derived=derived,
        )
        full_text = "\n".join(
            [
                entity.title or "",
                entity.body_raw or "",
                " ".join(derived.get("requirements") or []),
                " ".join(derived.get("decisions") or []),
                " ".join(derived.get("constraints") or []),
                " ".join(
                    doc.get("body_text") or doc.get("title") or ""
                    for doc in (entity.metadata_json or {}).get("external_docs") or []
                    if isinstance(doc, dict)
                ),
            ]
        )
        # Include structured metadata in embedding text for better work→code recall.
        meta = entity.metadata_json or {}
        meta_bits: list[str] = []
        if meta.get("priority"):
            meta_bits.append(f"Priority: {meta['priority']}")
        if meta.get("assignee"):
            meta_bits.append(f"Assigned to {meta['assignee']}")
        if meta.get("labels"):
            labels = meta.get("labels") or []
            if isinstance(labels, list):
                meta_bits.append(f"Labels: {', '.join(str(x) for x in labels)}")
        if meta.get("components"):
            comps = meta.get("components") or []
            if isinstance(comps, list):
                names = [
                    c.get("name") if isinstance(c, dict) else str(c) for c in comps
                ]
                meta_bits.append(f"Components: {', '.join(str(n) for n in names if n)}")
        if meta_bits:
            full_text = full_text + "\n" + "\n".join(meta_bits)

        # Notion section-aware chunking when blocks_json is present.
        section_texts: list[str] = []
        if entity.provider == "notion" and isinstance(meta.get("blocks_json"), list):
            try:
                from app.work.notion_chunker import chunk_by_sections

                for section in chunk_by_sections(meta["blocks_json"]):
                    title = section.get("section_title") or ""
                    text = section.get("text") or ""
                    if text:
                        section_texts.append(f"{title}\n{text}".strip())
            except Exception:
                section_texts = []

        if section_texts:
            # Store each section as its own chunk via repeated chunk_and_store calls
            # by concatenating with separators for the primary FTS body, then
            # indexing section texts individually.
            chunks = []
            for idx, section_text in enumerate(section_texts):
                part = self._work_index.chunk_and_store(
                    project_id=pid,
                    entity_id=eid,
                    entity_external_id=entity.external_id,
                    text=section_text,
                )
                for c in part:
                    c["chunk_index"] = idx
                chunks.extend(part)
        else:
            chunks = self._work_index.chunk_and_store(
                project_id=pid,
                entity_id=eid,
                entity_external_id=entity.external_id,
                text=full_text,
            )

        vector_store = get_connector_vector_store()
        if vector_store is not None and chunks:
            texts = [c["text"] for c in chunks]
            vectors = await embed_connector_texts_async(texts)
            points = []
            for chunk, vector in zip(chunks, vectors, strict=False):
                points.append(
                    (
                        chunk["chunk_id"],
                        vector,
                        {
                            "doc_type": "work_chunk",
                            "entity_id": eid,
                            "external_id": entity.external_id,
                            "chunk_index": chunk["chunk_index"],
                        },
                    )
                )
            vector_store.upsert_vectors(project_id=binding.project_id, points=points)
