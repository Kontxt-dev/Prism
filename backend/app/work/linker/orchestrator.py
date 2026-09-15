from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.intelligence.dependencies import get_intelligence_repository
from app.repositories.work_repository import ContextRelationRepository, WorkEntityRepository
from app.work.linker.explicit import ExplicitLinker
from app.work.linker.historical import HistoricalLinker
from app.work.linker.semantic import SemanticLinker
from app.work.linker.structural import StructuralLinker

_CODE_TARGET_TYPES = {"code_symbol", "code_file", "code_community"}


class LinkerOrchestrator:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._context_relations = ContextRelationRepository(session)
        self._work_entities = WorkEntityRepository(session)
        self._intelligence = get_intelligence_repository()
        self._explicit = ExplicitLinker(self._intelligence)
        self._structural = StructuralLinker(self._intelligence)
        self._semantic = SemanticLinker(self._intelligence)
        self._historical = HistoricalLinker(session)

    async def link_entity(self, entity: Any) -> list[Any]:
        derived = entity.body_derived_json or {}
        metadata = entity.metadata_json or {}
        query_text = " ".join(
            [
                entity.title or "",
                entity.body_raw or "",
                " ".join(derived.get("requirements") or []),
                " ".join(derived.get("decisions") or []),
                " ".join(derived.get("constraints") or []),
            ]
        ).strip()

        candidates: list[dict[str, Any]] = []
        candidates.extend(
            self._explicit.build_links(
                entity_id=str(entity.id),
                title=entity.title,
                body=entity.body_raw,
                derived=derived,
                metadata=metadata,
                project_id=str(entity.project_id),
            )
        )
        candidates.extend(
            self._structural.build_links(
                project_id=entity.project_id,
                components=metadata.get("components") or [],
                labels=metadata.get("labels") or [],
            )
        )
        candidates.extend(
            await self._historical.build_links(project_id=entity.project_id, entity=entity)
        )
        candidates.extend(
            await self._semantic.build_links(project_id=entity.project_id, query_text=query_text)
        )

        saved: list[Any] = []
        for candidate in self._dedupe(candidates):
            target_type = candidate["to_target_type"]
            if target_type not in _CODE_TARGET_TYPES:
                if target_type == "work_reference":
                    await self._link_work_reference(entity, candidate)
                continue

            rel = await self._context_relations.upsert_relation(
                project_id=entity.project_id,
                from_entity_id=entity.id,
                to_target_type=target_type,
                to_target_id=candidate["to_target_id"],
                relation_type=candidate["relation_type"],
                confidence=float(candidate["confidence"]),
                source=candidate["source"],
                evidence_json=candidate.get("evidence"),
            )
            saved.append(rel)
        return saved

    async def _link_work_reference(self, entity: Any, candidate: dict[str, Any]) -> None:
        from app.repositories.work_repository import WorkRelationRepository

        external_id = candidate["to_target_id"]
        target_provider = external_id.split(":", 1)[0] if ":" in external_id else entity.provider
        other = await self._work_entities.get_by_external_id(
            entity.project_id, target_provider, external_id
        )
        if other is None:
            return
        relations = WorkRelationRepository(self._session)
        await relations.upsert_relation(
            project_id=entity.project_id,
            from_entity_id=entity.id,
            to_entity_id=other.id,
            relation_type="relates_to",
            confidence=float(candidate.get("confidence", 0.9)),
            source=candidate.get("source", "explicit"),
            evidence_json=candidate.get("evidence"),
        )

    def _dedupe(self, links: list[dict[str, Any]]) -> list[dict[str, Any]]:
        best: dict[str, dict[str, Any]] = {}
        for link in links:
            key = f"{link['to_target_type']}:{link['to_target_id']}:{link['relation_type']}"
            if key not in best or link["confidence"] > best[key]["confidence"]:
                best[key] = link
        return sorted(best.values(), key=lambda x: x["confidence"], reverse=True)
