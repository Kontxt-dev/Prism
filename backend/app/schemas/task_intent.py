"""Task intent schemas for the Prism control plane (not retrieval QueryClass)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class TaskKind(StrEnum):
    LOCATE = "locate"
    EXPLAIN = "explain"
    FIX = "fix"
    IMPLEMENT_NEW = "implement_new"
    REFACTOR = "refactor"
    TEST = "test"
    DOCS = "docs"
    CHORE = "chore"


class BlastRadius(StrEnum):
    TINY = "tiny"
    MEDIUM = "medium"
    BIG = "big"


class ModelTier(StrEnum):
    CHEAP = "cheap"
    BALANCED = "balanced"
    STRONG = "strong"


class TaskIntent(BaseModel):
    kind: TaskKind
    blast_radius: BlastRadius = BlastRadius.MEDIUM
    needs_grill: bool = False
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    suggested_model_tier: ModelTier = ModelTier.BALANCED
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    grill_questions: list[str] = Field(default_factory=list)

    @property
    def contract_kind(self) -> str:
        if self.kind in {TaskKind.LOCATE, TaskKind.EXPLAIN}:
            return "locate"
        if self.kind == TaskKind.FIX:
            return "fix"
        if self.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
            return "implement_new"
        if self.kind == TaskKind.DOCS:
            return "docs"
        return "chore"

    @property
    def is_build(self) -> bool:
        return self.contract_kind in {"implement_new", "fix", "docs", "chore"}
