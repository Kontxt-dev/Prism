"""Budgeted obligation-driven retrieval controller.

Unifies channel fan-out, obligation coverage searches, and coverage packing so
QueryService / assembler / chat do not each invent their own iteration loops.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.intelligence.coverage_pack import rerank_per_obligation, select_coverage_pack
from app.intelligence.evidence_span import normalize_hits
from app.intelligence.obligation_planner import (
    RetrievalPlan,
    obligation_coverage,
    plan_obligations,
)


SearchFn = Callable[..., Awaitable[list[dict[str, Any]]]]
RerankFn = Callable[..., Awaitable[list[tuple[str, float]]]]


@dataclass
class RetrievalBudget:
    max_search_calls: int = 6
    max_wall_ms: int = 12000
    max_obligation_searches: int = 4
    pack_token_budget: int = 6000


@dataclass
class OrchestratorResult:
    hits: list[dict[str, Any]]
    plan: RetrievalPlan
    coverage: dict[str, Any]
    search_calls: int
    elapsed_ms: int
    pack: dict[str, Any] = field(default_factory=dict)
    stopped_reason: str = "complete"


class RetrievalOrchestrator:
    """Single controller for hybrid + obligation retrieval under a hard budget."""

    def __init__(
        self,
        *,
        search_fn: SearchFn,
        voyage_rerank: RerankFn | None = None,
        budget: RetrievalBudget | None = None,
    ) -> None:
        self._search = search_fn
        self._voyage_rerank = voyage_rerank
        self._budget = budget or RetrievalBudget()

    async def retrieve(
        self,
        *,
        project_id: UUID,
        query: str,
        limit: int = 12,
        mode: str = "hybrid",
        disabled_channels: set[str] | None = None,
    ) -> OrchestratorResult:
        started = time.perf_counter()
        plan = plan_obligations(query)
        search_calls = 0
        collected: list[dict[str, Any]] = []

        try:
            from app.observability.tracing import span as otel_span
        except Exception:
            otel_span = None

        async def _one_search(q: str) -> list[dict[str, Any]]:
            nonlocal search_calls
            if search_calls >= self._budget.max_search_calls:
                return []
            if (time.perf_counter() - started) * 1000 >= self._budget.max_wall_ms:
                return []
            search_calls += 1
            rows = await self._search(
                project_id,
                q,
                limit=max(limit, 16),
                mode=mode,
                disabled_channels=disabled_channels,
            )
            return normalize_hits(rows or [])

        span_cm = (
            otel_span("retrieval.orchestrator", query_len=len(query or ""))
            if otel_span
            else nullcontext()
        )
        with span_cm:
            # Primary hybrid pass.
            primary = await _one_search(query)
            collected.extend(primary)

            # Parallel obligation deepeners (capped).
            obligation_queries: list[str] = []
            for obl in plan.obligations:
                terms = [t for t in obl.search_terms if t][:3]
                if not terms:
                    continue
                q = " ".join(terms)
                if obl.path_hints:
                    q = f"{q} {obl.path_hints[0]}"
                obligation_queries.append(q)
                if len(obligation_queries) >= self._budget.max_obligation_searches:
                    break

            if obligation_queries and search_calls < self._budget.max_search_calls:
                remaining = self._budget.max_search_calls - search_calls
                batch = obligation_queries[:remaining]
                results = await asyncio.gather(
                    *[_one_search(q) for q in batch], return_exceptions=True
                )
                for result in results:
                    if isinstance(result, list):
                        for hit in result:
                            channels = set(hit.get("match_channels") or [])
                            channels.add("obligation")
                            hit["match_channels"] = sorted(channels)
                            collected.append(hit)

            # Dedup by evidence key.
            deduped = _dedupe(collected)

            # Optional per-obligation rerank.
            if self._voyage_rerank is not None and deduped:
                before_rerank = list(deduped)
                try:
                    reranked = await rerank_per_obligation(
                        query=query,
                        plan=plan,
                        candidates=deduped,
                        voyage_rerank=self._voyage_rerank,
                        top_k=plan.rerank_budget,
                    )
                    # Guard: never replace a non-empty candidate set with [].
                    if reranked:
                        deduped = reranked
                    else:
                        deduped = before_rerank
                except Exception:
                    deduped = before_rerank

            packed = select_coverage_pack(
                plan=plan,
                candidates=deduped,
                token_budget=self._budget.pack_token_budget,
            )
            selected = normalize_hits(packed.items)[: max(limit, plan.pack_budget)]
            coverage = obligation_coverage(plan, selected)

            # One targeted re-search for still-missing required obligations.
            missing = coverage.get("missing") or []
            if missing and search_calls < self._budget.max_search_calls:
                for miss in missing[:2]:
                    obl = next((o for o in plan.obligations if o.id == miss.get("id")), None)
                    if obl is None:
                        continue
                    q = " ".join((obl.search_terms or [obl.description])[:4])
                    extra = await _one_search(q)
                    for hit in extra:
                        channels = set(hit.get("match_channels") or [])
                        channels.add(f"obligation:{obl.id}")
                        hit["match_channels"] = sorted(channels)
                    deduped = _dedupe([*selected, *extra, *deduped])
                packed = select_coverage_pack(
                    plan=plan,
                    candidates=deduped,
                    token_budget=self._budget.pack_token_budget,
                )
                selected = normalize_hits(packed.items)[: max(limit, plan.pack_budget)]
                coverage = obligation_coverage(plan, selected)

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            stopped = "complete" if coverage.get("complete") else "budget_or_partial"
            if elapsed_ms >= self._budget.max_wall_ms:
                stopped = "wall_budget"
            elif search_calls >= self._budget.max_search_calls:
                stopped = "search_budget"

            return OrchestratorResult(
                hits=selected,
                plan=plan,
                coverage=coverage,
                search_calls=search_calls,
                elapsed_ms=elapsed_ms,
                pack={
                    "token_estimate": packed.token_estimate,
                    "per_obligation_top": packed.per_obligation_top,
                    "coverage": coverage,
                },
                stopped_reason=stopped,
            )


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = str(
            row.get("evidence_id")
            or row.get("chunk_id")
            or row.get("symbol_id")
            or f"{row.get('file_path')}:{row.get('start_line')}:{row.get('end_line')}"
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out
