from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.context_relation import ContextRelation
from app.db.models.work_entity import WorkEntity


class HistoricalLinker:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def build_links(
        self,
        *,
        project_id: UUID,
        entity: WorkEntity,
    ) -> list[dict[str, Any]]:
        metadata = entity.metadata_json or {}
        components = set(metadata.get("components") or [])
        labels = set(metadata.get("labels") or [])
        if not components and not labels:
            return []

        stmt = (
            select(ContextRelation, WorkEntity)
            .join(WorkEntity, WorkEntity.id == ContextRelation.from_entity_id)
            .where(
                WorkEntity.project_id == project_id,
                WorkEntity.id != entity.id,
                WorkEntity.entity_type == "work_item",
                WorkEntity.tombstoned_at.is_(None),
                ContextRelation.user_rejected.is_(False),
                ContextRelation.confidence >= 0.7,
            )
            .limit(300)
        )
        result = await self._session.execute(stmt)
        rows = list(result.all())
        if not rows:
            return []

        target_counts: dict[tuple[str, str], int] = {}
        for rel, other in rows:
            other_meta = other.metadata_json or {}
            other_components = set(other_meta.get("components") or [])
            other_labels = set(other_meta.get("labels") or [])
            component_overlap = components & other_components
            label_overlap = labels & other_labels
            if not component_overlap and not label_overlap:
                continue
            key = (rel.to_target_type, rel.to_target_id)
            weight = len(component_overlap) * 2 + len(label_overlap)
            target_counts[key] = target_counts.get(key, 0) + weight

        if not target_counts:
            return []

        max_count = max(target_counts.values())
        links: list[dict[str, Any]] = []
        for (target_type, target_id), count in target_counts.items():
            confidence = min(0.92, 0.55 + (count / max_count) * 0.37)
            links.append(
                {
                    "to_target_type": target_type,
                    "to_target_id": target_id,
                    "relation_type": "historically_changed",
                    "confidence": confidence,
                    "source": "historical",
                    "evidence": {
                        "components": list(components),
                        "labels": list(labels),
                        "historical_weight": count,
                    },
                }
            )
        return sorted(links, key=lambda x: x["confidence"], reverse=True)[:5]
