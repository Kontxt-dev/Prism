from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import RelationSource
from app.db.models.context_relation import ContextRelation
from app.repositories.work_repository import ContextRelationRepository

_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")


class FeedbackFlywheel:
    """Promote confirmed work-to-code links from dev artifacts like commits and PRs."""

    def __init__(self, session: AsyncSession) -> None:
        self._context_relations = ContextRelationRepository(session)
        self._session = session

    @staticmethod
    def extract_issue_keys(text: str) -> list[str]:
        return list(dict.fromkeys(_ISSUE_KEY_RE.findall(text or "")))

    async def record_dev_artifact(
        self,
        *,
        project_id: UUID,
        issue_key: str,
        changed_files: list[str],
        artifact_type: str,
        artifact_id: str,
    ) -> list[ContextRelation]:
        from app.repositories.work_repository import WorkEntityRepository

        entities = WorkEntityRepository(self._session)
        entity = await entities.get_by_key(project_id, issue_key)
        if entity is None:
            return []

        saved: list[ContextRelation] = []
        for path in changed_files:
            rel = await self._context_relations.upsert_relation(
                project_id=project_id,
                from_entity_id=entity.id,
                to_target_type="code_file",
                to_target_id=path,
                relation_type="historically_changed",
                confidence=1.0,
                source=RelationSource.HISTORICAL.value,
                evidence_json={
                    "artifact_type": artifact_type,
                    "artifact_id": artifact_id,
                    "confirmed": True,
                    "auto_confirmed": True,
                },
                auto_confirmed=True,
            )
            saved.append(rel)
            await self._record_pattern_cache(project_id, entity, rel)
        from app.work.linker_calibration import LinkerCalibrationService

        LinkerCalibrationService.invalidate_cache(project_id)
        return saved

    async def confirm_relation(self, relation_id: UUID) -> ContextRelation | None:
        rel = await self._context_relations.confirm_relation(relation_id)
        if rel is not None:
            from app.repositories.work_repository import WorkEntityRepository

            entity = await WorkEntityRepository(self._session).get_by_id(rel.from_entity_id)
            if entity is not None:
                await self._record_pattern_cache(rel.project_id, entity, rel)
            from app.work.linker_calibration import LinkerCalibrationService

            LinkerCalibrationService.invalidate_cache(rel.project_id)
        return rel

    async def reject_relation(self, relation_id: UUID) -> ContextRelation | None:
        rel = await self._context_relations.reject_relation(relation_id)
        if rel is not None:
            from app.work.linker_calibration import LinkerCalibrationService

            LinkerCalibrationService.invalidate_cache(rel.project_id)
        return rel

    async def list_pending_relations(self, project_id: UUID, entity_id: UUID) -> list[ContextRelation]:
        stmt = select(ContextRelation).where(
            ContextRelation.project_id == project_id,
            ContextRelation.from_entity_id == entity_id,
            ContextRelation.user_confirmed.is_(False),
            ContextRelation.user_rejected.is_(False),
            ContextRelation.confidence < 0.85,
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def _record_pattern_cache(
        self, project_id: UUID, entity: Any, rel: ContextRelation
    ) -> None:
        from app.intelligence.dependencies import get_intelligence_store
        from app.work.ticket_pattern_cache import TicketPatternCache

        derived = entity.body_derived_json or {}
        query_text = " ".join(
            [
                entity.title or "",
                entity.body_raw or "",
                " ".join(derived.get("requirements") or []),
                " ".join(derived.get("decisions") or []),
            ]
        )
        cache = TicketPatternCache(get_intelligence_store())
        cache.record_targets(
            str(project_id),
            query_text,
            [
                {
                    "to_target_type": rel.to_target_type,
                    "to_target_id": rel.to_target_id,
                    "confidence": rel.confidence,
                }
            ],
            source=rel.source,
        )
