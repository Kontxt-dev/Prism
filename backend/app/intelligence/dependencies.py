from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from app.intelligence.repository import IntelligenceRepository
from app.intelligence.store import IntelligenceStore
from app.work.work_intelligence_repository import WorkIntelligenceRepository

_store: IntelligenceStore | None = None


def init_intelligence_store(db_path: Path) -> IntelligenceStore:
    global _store
    _store = IntelligenceStore(db_path)
    return _store


def get_intelligence_store() -> IntelligenceStore:
    if _store is None:
        msg = "Intelligence store is not initialized"
        raise RuntimeError(msg)
    return _store


def get_intelligence_repository() -> IntelligenceRepository:
    return IntelligenceRepository(get_intelligence_store())


def get_work_intelligence_repository() -> WorkIntelligenceRepository:
    return WorkIntelligenceRepository(get_intelligence_store())
