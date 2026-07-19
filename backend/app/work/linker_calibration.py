from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.context_relation import ContextRelation

# Baseline precision estimates used when no feedback exists yet.
_DEFAULT_SOURCE_MULTIPLIERS: dict[str, float] = {
    "explicit": 1.0,
    "user_confirmed": 1.05,
    "structural": 0.95,
    "historical": 0.92,
    "historical_ticket": 0.92,
    "semantic": 0.85,
    "pattern_lexical": 0.82,
    "pattern_semantic": 0.84,
    "pattern_domain": 0.8,
    "inferred": 0.8,
}

_MIN_FEEDBACK_EVENTS = 1
_CACHE_TTL_SEC = 300
_multiplier_cache: dict[str, tuple[float, dict[str, float]]] = {}


class LinkerCalibrationService:
    """Calibrate linker confidence from user confirm/reject feedback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def invalidate_cache(project_id: UUID) -> None:
        _multiplier_cache.pop(str(project_id), None)

    async def get_source_multipliers(self, project_id: UUID) -> dict[str, float]:
        pid = str(project_id)
        cached = _multiplier_cache.get(pid)
        if cached and (time.time() - cached[0]) < _CACHE_TTL_SEC:
            return dict(cached[1])

        confirmed_case = case(
            (
                or_(
                    ContextRelation.user_confirmed.is_(True),
                    ContextRelation.confidence >= 0.99,
                ),
                1,
            ),
            else_=0,
        )
        stmt = (
            select(
                ContextRelation.source,
                func.sum(confirmed_case).label("confirmed"),
                func.sum(case((ContextRelation.user_rejected.is_(True), 1), else_=0)).label(
                    "rejected"
                ),
            )
            .where(ContextRelation.project_id == project_id)
            .group_by(ContextRelation.source)
        )
        result = await self._session.execute(stmt)
        multipliers = dict(_DEFAULT_SOURCE_MULTIPLIERS)

        for row in result.all():
            source = str(row.source or "inferred")
            confirmed = int(row.confirmed or 0)
            rejected = int(row.rejected or 0)
            total = confirmed + rejected
            if total < _MIN_FEEDBACK_EVENTS:
                continue
            precision = confirmed / total
            baseline = _DEFAULT_SOURCE_MULTIPLIERS.get(source, 0.85)
            weight = min(0.85, total / 15)
            multipliers[source] = baseline * (1 - weight) + precision * weight

        _multiplier_cache[pid] = (time.time(), dict(multipliers))
        return multipliers

    async def get_rejection_penalties(
        self, project_id: UUID, entity_id: UUID | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(ContextRelation).where(
            ContextRelation.project_id == project_id,
            ContextRelation.user_rejected.is_(True),
        )
        result = await self._session.execute(stmt)
        penalties: list[dict[str, Any]] = []
        seen: set[str] = set()
        for rel in result.scalars().all():
            key = f"{rel.source}:{rel.to_target_type}:{rel.to_target_id}"
            if key in seen:
                continue
            seen.add(key)
            penalties.append(
                {
                    "source": rel.source,
                    "to_target_type": rel.to_target_type,
                    "to_target_id": rel.to_target_id,
                    "penalty": 0.35,
                    "scope": "project",
                }
            )
        return penalties

    def apply_calibration(
        self,
        targets: list[dict[str, Any]],
        *,
        source_multipliers: dict[str, float],
        rejection_penalties: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        calibrated: list[dict[str, Any]] = []
        for target in targets:
            score = float(target.get("confidence") or 0)
            source = str(target.get("source") or "inferred")
            score *= source_multipliers.get(source, 0.85)

            for penalty in rejection_penalties:
                if penalty.get("source") != source:
                    continue
                if penalty.get("to_target_type") != target.get("to_target_type"):
                    if penalty.get("to_target_type") != "code_file":
                        continue
                penalty_id = penalty.get("to_target_id") or ""
                target_id = target.get("symbol_id") or target.get("file_path") or ""
                if penalty_id and target_id and (
                    penalty_id == target_id
                    or str(target_id).endswith(penalty_id)
                    or penalty_id in str(target_id)
                ):
                    score -= float(penalty.get("penalty") or 0.35)

            updated = dict(target)
            updated["confidence"] = max(0.05, min(0.99, score))
            calibrated.append(updated)
        return calibrated
