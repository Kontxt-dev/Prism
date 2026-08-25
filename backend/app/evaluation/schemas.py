"""Schemas for evaluation queries and results."""

from __future__ import annotations

from pydantic import BaseModel


class EvalQuery(BaseModel):
    """A single evaluation query with gold standard answers."""

    id: str
    query: str
    gold_work_key: str | None  # KAN-115 or notion:{page_id}
    gold_files: list[str]
    gold_symbols: list[str] | None = None
    project_id: str


class EvalResult(BaseModel):
    """Result of evaluating a single query."""

    query_id: str
    resolved_work_key: str | None
    anchor_correct: bool
    anchor_confidence: float
    files_retrieved: list[str]
    recall_at_5: float
    precision_at_1: float
    latency_ms: float


class EvalReport(BaseModel):
    """Aggregate evaluation report across multiple queries."""

    total_queries: int
    anchor_accuracy: float
    mean_anchor_confidence: float
    mean_recall_at_5: float
    mean_precision_at_1: float
    median_latency_ms: float
    p95_latency_ms: float
    results: list[EvalResult]
