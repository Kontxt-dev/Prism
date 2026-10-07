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
from app.intelligence.rerank_apply import apply_voyage_rerank_to_hits
from app.intelligence.obligation_planner import (
    Obligation,
    RetrievalPlan,
    obligation_coverage,
    plan_obligations,
    plan_obligations_async,
)


SearchFn = Callable[..., Awaitable[list[dict[str, Any]]]]
RerankFn = Callable[..., Awaitable[list[tuple[str, float]]]]
NeighborFn = Callable[[UUID, list[str]], Awaitable[list[dict[str, Any]]] | list[dict[str, Any]]]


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
    retrieval_plan: RetrievalPlan | None = None
    rerank_plan: RetrievalPlan | None = None


class RetrievalOrchestrator:
    """Single controller for hybrid + obligation retrieval under a hard budget."""

    def __init__(
        self,
        *,
        search_fn: SearchFn,
        voyage_rerank: RerankFn | None = None,
        budget: RetrievalBudget | None = None,
        gateway: Any | None = None,
        neighbor_fn: NeighborFn | None = None,
    ) -> None:
        self._search = search_fn
        self._voyage_rerank = voyage_rerank
        self._budget = budget or RetrievalBudget()
        self._gateway = gateway
        self._neighbor_fn = neighbor_fn

    async def retrieve(
        self,
        *,
        project_id: UUID,
        query: str,
        limit: int = 12,
        mode: str = "hybrid",
        disabled_channels: set[str] | None = None,
        llm_plan: bool = True,
    ) -> OrchestratorResult:
        """``llm_plan=False`` keeps the rerank-stage plan heuristic, skipping the
        LLM decomposition round-trip (~1-4s) for latency-bound callers."""
        started = time.perf_counter()
        retrieval_plan = await plan_obligations_async(
            query, self._gateway, stage="retrieval"
        )
        if llm_plan:
            rerank_plan = await plan_obligations_async(query, self._gateway, stage="rerank")
        else:
            rerank_plan = plan_obligations(query)
        # Default path never hits plan_obligations_heuristic's obligation loop.
        # Copy the soft callers sweep onto both plans so CHANGE queries still
        # fan out to call sites under the orchestrator.
        heuristic_plan = _heuristic_obligation_plan(query)
        inject_caller_sweep(retrieval_plan, heuristic_plan)
        inject_caller_sweep(rerank_plan, heuristic_plan)
        plan = rerank_plan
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
            # Primary hybrid pass + parallel obligation deepeners (capped). The
            # deepeners don't depend on the primary results, so all searches
            # run concurrently; hits are collected primary-first, in the same
            # order as a sequential run.
            obligation_queries: list[str] = []
            for obl in retrieval_plan.obligations:
                terms = [t for t in obl.search_terms if t][:3]
                if not terms:
                    continue
                q = " ".join(terms)
                if obl.path_hints:
                    q = f"{q} {obl.path_hints[0]}"
                obligation_queries.append(q)
                if len(obligation_queries) >= self._budget.max_obligation_searches:
                    break

            # The primary search counts against the budget before the batch.
            remaining = max(0, self._budget.max_search_calls - 1)
            batch = obligation_queries[:remaining]
            primary, *results = await asyncio.gather(
                _one_search(query),
                *[_one_search(q) for q in batch],
                return_exceptions=True,
            )
            if isinstance(primary, BaseException):
                raise primary
            collected.extend(primary)
            if batch:
                for result in results:
                    if isinstance(result, list):
                        for hit in result:
                            channels = set(hit.get("match_channels") or [])
                            channels.add("obligation")
                            hit["match_channels"] = sorted(channels)
                            collected.append(hit)

            # Dedup by evidence key.
            deduped = _dedupe(collected)
            rerank_passes = 0
            final_pool: list[dict[str, Any]] = []

            # Optional per-obligation rerank.
            if self._voyage_rerank is not None and deduped:
                rerank_passes = 1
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

            # Obligation-aware graph deepen when coverage still incomplete.
            missing = coverage.get("missing") or []
            if (
                missing
                and self._neighbor_fn is not None
                and (time.perf_counter() - started) * 1000 < self._budget.max_wall_ms
            ):
                seed_ids = [
                    str(h.get("symbol_id"))
                    for h in selected
                    if h.get("symbol_id")
                ][:8]
                if seed_ids:
                    try:
                        neighbors = self._neighbor_fn(project_id, seed_ids)
                        if asyncio.iscoroutine(neighbors):
                            neighbors = await neighbors
                    except Exception:
                        neighbors = []
                    if neighbors:
                        for hit in neighbors:
                            channels = set(hit.get("match_channels") or [])
                            channels.add("graph:obligation")
                            hit["match_channels"] = sorted(channels)
                        deduped = _dedupe([*selected, *list(neighbors), *deduped])
                        packed = select_coverage_pack(
                            plan=plan,
                            candidates=deduped,
                            token_budget=self._budget.pack_token_budget,
                        )
                        selected = normalize_hits(packed.items)[
                            : max(limit, plan.pack_budget)
                        ]
                        coverage = obligation_coverage(plan, selected)

            # Pass 2: final merge rerank over all collected candidates.
            final_pool = _dedupe([*deduped, *selected])
            if self._voyage_rerank is not None and final_pool:
                try:
                    final_reranked = await apply_voyage_rerank_to_hits(
                        query,
                        final_pool[:100],
                        top_k=max(limit, plan.pack_budget, 24),
                        voyage_rerank_fn=self._voyage_rerank,
                        tag="voyage_rerank_final",
                    )
                    if final_reranked:
                        rerank_passes = 2
                        deduped = final_reranked
                        packed = select_coverage_pack(
                            plan=plan,
                            candidates=deduped,
                            token_budget=self._budget.pack_token_budget,
                        )
                        selected = normalize_hits(packed.items)[
                            : max(limit, plan.pack_budget)
                        ]
                        coverage = obligation_coverage(plan, selected)
                except Exception:
                    pass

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
                    "plan_source": getattr(plan, "source", "heuristic"),
                    "retrieval_plan_source": getattr(retrieval_plan, "source", "heuristic"),
                    "rerank_passes": rerank_passes,
                    "final_rerank_count": len(final_pool[:100]) if final_pool else 0,
                },
                stopped_reason=stopped,
                retrieval_plan=retrieval_plan,
                rerank_plan=rerank_plan,
            )


def _heuristic_obligation_plan(query: str):
    from app.context.obligations import plan_obligations_heuristic

    return plan_obligations_heuristic(query)


def inject_caller_sweep(plan: RetrievalPlan, heuristic_plan: Any | None) -> None:
    """Copy heuristic callers/consumers/clause hops onto an orchestrator plan."""
    if plan is None or heuristic_plan is None:
        return
    existing = {getattr(o, "id", "") for o in (plan.obligations or [])}
    for obl in heuristic_plan.obligations or []:
        oid = getattr(obl, "id", "")
        if oid not in {"callers", "consumers"} and not str(oid).startswith("clause_"):
            continue
        if oid in existing or not obl.search_terms:
            continue
        plan.obligations.append(
            Obligation(
                id=oid,
                description=obl.description,
                search_terms=list(obl.search_terms),
                path_hints=list(obl.path_hints or []),
                required=bool(getattr(obl, "must_ground", False)),
                min_channel_hits=1,
            )
        )
        existing.add(oid)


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
