"""Schemas for the Prompt Synthesis Engine.

These are the data contracts flowing through:
  Retrieve → Pack → Locate → Validate → Compile
"""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


# ── Error / ticket context ────────────────────────────────────────────────────

class StackFrame(BaseModel):
    path: str
    line: int
    function: str | None = None
    in_app: bool = True
    snippet: str | None = None


class ErrorContext(BaseModel):
    source: Literal["sentry", "paste", "log"] = "paste"
    title: str
    message: str
    stack_frames: list[StackFrame] = Field(default_factory=list)
    release: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    url: str | None = None


class TicketContext(BaseModel):
    source: Literal["jira", "linear", "paste"] = "paste"
    key: str | None = None
    title: str
    description: str
    acceptance_criteria: list[str] = Field(default_factory=list)


# ── Retrieval ─────────────────────────────────────────────────────────────────

class ScoredSymbol(BaseModel):
    path: str
    name: str
    kind: str
    line_start: int
    line_end: int
    parent: str | None = None
    signature: str | None = None
    score: float
    match_reason: str = ""


class ScoredFile(BaseModel):
    path: str
    language: str | None = None
    domain: str | None = None
    score: float
    match_reason: str = ""
    matched_symbols: list[ScoredSymbol] = Field(default_factory=list)


# ── Context packing ───────────────────────────────────────────────────────────

class PackedTier(BaseModel):
    tier: Literal["full", "slice", "metadata", "graph"]


class PackedFile(BaseModel):
    path: str
    language: str | None = None
    domain: str | None = None
    tier: Literal["full", "slice", "metadata", "graph"]
    content: str | None = None       # Tier 1/2: actual source or slice
    symbols: list[ScoredSymbol] = Field(default_factory=list)
    imports: list[str] = Field(default_factory=list)
    graph_edges: list[str] = Field(default_factory=list)  # "A → B"
    token_estimate: int = 0


class PackedContext(BaseModel):
    project_id: UUID
    task: str
    task_type: str
    stack: dict = Field(default_factory=dict)
    files: list[PackedFile] = Field(default_factory=list)
    error_context: ErrorContext | None = None
    ticket_context: TicketContext | None = None
    hot_context: dict = Field(default_factory=dict)
    total_tokens: int = 0


# ── Change plan (Locator output) ──────────────────────────────────────────────

class ChangeTarget(BaseModel):
    path: str
    symbol_name: str | None = None
    symbol_kind: str | None = None
    line_start: int
    line_end: int
    change_type: Literal["edit", "create", "delete", "read_only"] = "edit"
    instruction: str          # one precise sentence for the prompt
    rationale: str


class ChangePlan(BaseModel):
    goal: str
    approach: str
    primary_targets: list[ChangeTarget] = Field(default_factory=list)
    secondary_targets: list[ChangeTarget] = Field(default_factory=list)
    read_only: list[ChangeTarget] = Field(default_factory=list)
    test_plan: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    clarifying_questions: list[str] = Field(default_factory=list)


# ── API request / response ────────────────────────────────────────────────────

class SynthesizeRequest(BaseModel):
    task: str = Field(..., min_length=1, description="Raw user task description")
    task_type: Literal["fix", "feature", "refactor", "explain"] = "feature"
    output_format: Literal["cursor", "claude", "generic"] = "cursor"
    error_context: ErrorContext | None = None
    ticket_context: TicketContext | None = None


class SynthesizeResponse(BaseModel):
    task_id: UUID
    project_id: UUID
    prompt: str
    change_plan: ChangePlan
    confidence: float
    clarifying_questions: list[str] = Field(default_factory=list)
    tokens_estimated: int = 0
    targets_count: int = 0
