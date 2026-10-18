from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import SyncJobStatus, SyncStatus
from app.db.models.context_relation import ContextRelation
from app.db.models.entity_timeline import EntityTimeline
from app.db.models.project_binding import ProjectBinding
from app.db.models.sync_job import SyncJob
from app.db.models.work_entity import WorkEntity
from app.db.models.work_relation import WorkRelation
from app.repositories.base import BaseRepository


def _now() -> datetime:
    return datetime.now(UTC)


def content_hash(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


class ProjectBindingRepository(BaseRepository[ProjectBinding]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ProjectBinding)

    async def get_for_project(
        self,
        project_id: UUID,
        provider: str | None = None,
        *,
        include_inactive: bool = False,
    ) -> list[ProjectBinding]:
        stmt = select(ProjectBinding).where(ProjectBinding.project_id == project_id)
        if not include_inactive:
            stmt = stmt.where(ProjectBinding.is_active.is_(True))
        if provider:
            stmt = stmt.where(ProjectBinding.provider == provider)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id_for_user(self, binding_id: UUID, user_id: UUID) -> ProjectBinding | None:
        stmt = select(ProjectBinding).where(
            ProjectBinding.id == binding_id,
            ProjectBinding.user_id == user_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_binding(
        self,
        project_id: UUID,
        provider: str,
        external_resource_id: str,
    ) -> ProjectBinding | None:
        stmt = select(ProjectBinding).where(
            ProjectBinding.project_id == project_id,
            ProjectBinding.provider == provider,
            ProjectBinding.external_resource_id == external_resource_id,
            ProjectBinding.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_project_by_resource(
        self, provider: str, external_resource_id: str
    ) -> list[ProjectBinding]:
        stmt = select(ProjectBinding).where(
            ProjectBinding.provider == provider,
            ProjectBinding.external_resource_id == external_resource_id,
            ProjectBinding.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_for_provider(self, provider: str) -> list[ProjectBinding]:
        stmt = select(ProjectBinding).where(
            ProjectBinding.provider == provider,
            ProjectBinding.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def deactivate_for_user_provider(self, user_id: UUID, provider: str) -> int:
        """Retire bindings owned by this user for a connector disconnect."""
        stmt = select(ProjectBinding).where(
            ProjectBinding.user_id == user_id,
            ProjectBinding.provider == provider,
            ProjectBinding.is_active.is_(True),
        )
        result = await self._session.execute(stmt)
        rows = list(result.scalars().all())
        for row in rows:
            row.is_active = False
        return len(rows)


class WorkEntityRepository(BaseRepository[WorkEntity]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, WorkEntity)

    async def get_by_external_id(
        self, project_id: UUID, provider: str, external_id: str
    ) -> WorkEntity | None:
        stmt = select(WorkEntity).where(
            WorkEntity.project_id == project_id,
            WorkEntity.provider == provider,
            WorkEntity.external_id == external_id,
            WorkEntity.tombstoned_at.is_(None),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_log_by_external_id(
        self, project_id: UUID, external_id: str
    ) -> WorkEntity | None:
        """Look up a LOG entity by external_id without knowing the provider.

        Avoids capped list_for_project scans that miss digests under load.
        """
        from app.core.enums import WorkEntityType

        eid = (external_id or "").strip()
        if not eid:
            return None
        stmt = (
            select(WorkEntity)
            .where(
                WorkEntity.project_id == project_id,
                WorkEntity.external_id == eid,
                WorkEntity.entity_type == WorkEntityType.LOG.value,
                WorkEntity.tombstoned_at.is_(None),
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_external_id_any_tombstone_state(
        self, project_id: UUID, provider: str, external_id: str
    ) -> WorkEntity | None:
        """Like get_by_external_id but also matches tombstoned rows — used by
        upsert_entity's existence check. (project_id, provider, external_id)
        is uniquely constrained at the DB level regardless of tombstone
        state, so if this lookup excluded tombstoned rows the same way
        get_by_external_id does, a previously-tombstoned entity being
        re-synced would look "new", attempt an INSERT, and crash on the
        unique constraint — which rolls back the entire sync transaction."""
        stmt = select(WorkEntity).where(
            WorkEntity.project_id == project_id,
            WorkEntity.provider == provider,
            WorkEntity.external_id == external_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_key(self, project_id: UUID, work_key: str) -> WorkEntity | None:
        key = (work_key or "").strip()
        if not key:
            return None
        # Notion keys: "notion:page_id" or raw page UUID
        if key.lower().startswith("notion:") or (
            len(key) >= 32 and "-" in key and key.replace("-", "").isalnum()
        ):
            external_id = key if key.lower().startswith("notion:") else f"notion:{key}"
            return await self.get_by_external_id(project_id, "notion", external_id)
        # Jira issue keys: PROJ-123
        provider = "jira"
        external_id = f"jira:{key.upper()}"
        return await self.get_by_external_id(project_id, provider, external_id)

    async def get_by_ids(self, entity_ids: list[UUID]) -> list[WorkEntity]:
        if not entity_ids:
            return []
        stmt = select(WorkEntity).where(
            WorkEntity.id.in_(entity_ids),
            WorkEntity.tombstoned_at.is_(None),
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_for_project(
        self,
        project_id: UUID,
        *,
        entity_type: str | None = None,
        entity_types: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[WorkEntity]:
        stmt = select(WorkEntity).where(
            WorkEntity.project_id == project_id,
            WorkEntity.tombstoned_at.is_(None),
        )
        if entity_types:
            stmt = stmt.where(WorkEntity.entity_type.in_(entity_types))
        elif entity_type:
            stmt = stmt.where(WorkEntity.entity_type == entity_type)
        stmt = stmt.order_by(WorkEntity.source_updated_at.desc().nullslast()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def count_for_project(
        self, project_id: UUID, *, entity_types: Sequence[str] | None = None
    ) -> int:
        stmt = select(func.count()).select_from(WorkEntity).where(
            WorkEntity.project_id == project_id,
            WorkEntity.tombstoned_at.is_(None),
        )
        if entity_types:
            stmt = stmt.where(WorkEntity.entity_type.in_(entity_types))
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def upsert_entity(self, entity: WorkEntity) -> tuple[WorkEntity, bool]:
        existing = await self.get_by_external_id_any_tombstone_state(
            entity.project_id, entity.provider, entity.external_id
        )
        if existing is None:
            saved = await self.add(entity)
            return saved, True

        changed = existing.content_hash != entity.content_hash
        existing.binding_id = entity.binding_id
        existing.entity_type = entity.entity_type
        existing.title = entity.title
        existing.body_raw = entity.body_raw
        existing.body_derived_json = entity.body_derived_json
        existing.status = entity.status
        existing.external_url = entity.external_url
        existing.metadata_json = entity.metadata_json
        existing.permission_snapshot_json = entity.permission_snapshot_json
        existing.content_hash = entity.content_hash
        existing.source_updated_at = entity.source_updated_at
        # resolution_summary may be absent before migration; never fail upsert.
        try:
            summary = getattr(entity, "resolution_summary", None)
            if summary:
                existing.resolution_summary = summary
        except Exception:
            pass
        existing.tombstoned_at = None
        await self._session.flush()
        return existing, changed

    async def tombstone(self, entity_id: UUID) -> None:
        entity = await self.get_by_id(entity_id)
        if entity:
            entity.tombstoned_at = _now()
            await self._session.flush()


class WorkRelationRepository(BaseRepository[WorkRelation]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, WorkRelation)

    async def upsert_relation(
        self,
        *,
        project_id: UUID,
        from_entity_id: UUID,
        to_entity_id: UUID,
        relation_type: str,
        confidence: float,
        source: str,
        evidence_json: dict | None = None,
    ) -> WorkRelation:
        stmt = select(WorkRelation).where(
            WorkRelation.project_id == project_id,
            WorkRelation.from_entity_id == from_entity_id,
            WorkRelation.to_entity_id == to_entity_id,
            WorkRelation.relation_type == relation_type,
        )
        result = await self._session.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing:
            existing.confidence = confidence
            existing.source = source
            existing.evidence_json = evidence_json
            await self._session.flush()
            return existing

        rel = WorkRelation(
            project_id=project_id,
            from_entity_id=from_entity_id,
            to_entity_id=to_entity_id,
            relation_type=relation_type,
            confidence=confidence,
            source=source,
            evidence_json=evidence_json,
        )
        return await self.add(rel)

    async def list_for_entity(self, entity_id: UUID) -> list[WorkRelation]:
        stmt = select(WorkRelation).where(
            or_(
                WorkRelation.from_entity_id == entity_id,
                WorkRelation.to_entity_id == entity_id,
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_neighbors(
        self, entity_id: UUID, relation_types: list[str] | None = None
    ) -> list[WorkRelation]:
        stmt = select(WorkRelation).where(
            or_(
                WorkRelation.from_entity_id == entity_id,
                WorkRelation.to_entity_id == entity_id,
            )
        )
        if relation_types:
            stmt = stmt.where(WorkRelation.relation_type.in_(relation_types))
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


class ContextRelationRepository(BaseRepository[ContextRelation]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ContextRelation)

    async def upsert_relation(
        self,
        *,
        project_id: UUID,
        from_entity_id: UUID,
        to_target_type: str,
        to_target_id: str,
        relation_type: str,
        confidence: float,
        source: str,
        evidence_json: dict | None = None,
        auto_confirmed: bool = False,
    ) -> ContextRelation:
        stmt = select(ContextRelation).where(
            ContextRelation.project_id == project_id,
            ContextRelation.from_entity_id == from_entity_id,
            ContextRelation.to_target_type == to_target_type,
            ContextRelation.to_target_id == to_target_id,
            ContextRelation.relation_type == relation_type,
            ContextRelation.user_rejected.is_(False),
        )
        result = await self._session.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing:
            if confidence > existing.confidence:
                existing.confidence = confidence
                existing.source = source
                existing.evidence_json = evidence_json
                existing.last_verified_at = _now()
            if auto_confirmed and not existing.user_confirmed:
                existing.user_confirmed = True
                existing.confidence = max(existing.confidence, 1.0)
            await self._session.flush()
            return existing

        rel = ContextRelation(
            project_id=project_id,
            from_entity_id=from_entity_id,
            to_target_type=to_target_type,
            to_target_id=to_target_id,
            relation_type=relation_type,
            confidence=confidence,
            source=source,
            evidence_json=evidence_json,
            last_verified_at=_now(),
            user_confirmed=auto_confirmed,
        )
        return await self.add(rel)

    async def list_for_entity(
        self, entity_id: UUID, *, min_confidence: float = 0.0
    ) -> list[ContextRelation]:
        stmt = (
            select(ContextRelation)
            .where(
                ContextRelation.from_entity_id == entity_id,
                ContextRelation.user_rejected.is_(False),
                ContextRelation.confidence >= min_confidence,
            )
            .order_by(ContextRelation.confidence.desc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def confirm_relation(self, relation_id: UUID) -> ContextRelation | None:
        rel = await self.get_by_id(relation_id)
        if rel:
            rel.user_confirmed = True
            rel.confidence = 1.0
            rel.source = "user_confirmed"
            rel.last_verified_at = _now()
            await self._session.flush()
        return rel

    async def reject_relation(self, relation_id: UUID) -> ContextRelation | None:
        rel = await self.get_by_id(relation_id)
        if rel:
            rel.user_rejected = True
            await self._session.flush()
        return rel


class EntityTimelineRepository(BaseRepository[EntityTimeline]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, EntityTimeline)

    async def add_event(
        self,
        *,
        entity_id: UUID,
        project_id: UUID,
        event_type: str,
        payload_json: dict | None,
        occurred_at: datetime | None = None,
    ) -> EntityTimeline:
        event = EntityTimeline(
            entity_id=entity_id,
            project_id=project_id,
            event_type=event_type,
            payload_json=payload_json,
            occurred_at=occurred_at or _now(),
        )
        return await self.add(event)

    async def list_for_entity(self, entity_id: UUID, *, limit: int = 50) -> list[EntityTimeline]:
        stmt = (
            select(EntityTimeline)
            .where(EntityTimeline.entity_id == entity_id)
            .order_by(EntityTimeline.occurred_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


class SyncJobRepository(BaseRepository[SyncJob]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, SyncJob)

    async def create_job(self, binding_id: UUID, job_type: str) -> SyncJob:
        job = SyncJob(binding_id=binding_id, job_type=job_type, status=SyncJobStatus.QUEUED.value)
        return await self.add(job)

    async def mark_running(self, job_id: UUID) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = SyncJobStatus.RUNNING.value
            job.started_at = _now()
            await self._session.flush()

    async def mark_completed(self, job_id: UUID, cursor: str | None = None) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = SyncJobStatus.COMPLETED.value
            job.cursor = cursor
            job.finished_at = _now()
            await self._session.flush()

    async def mark_failed(self, job_id: UUID, error: str) -> None:
        job = await self.get_by_id(job_id)
        if job:
            job.status = SyncJobStatus.FAILED.value
            job.error = error
            job.finished_at = _now()
            await self._session.flush()
