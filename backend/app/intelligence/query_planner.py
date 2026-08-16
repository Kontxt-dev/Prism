"""Task-aware query planning for cheap-first multi-channel retrieval."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.intelligence.query_classify import (
    QueryClass,
    QueryClassification,
    _weights_for,
    classify_query,
)

if TYPE_CHECKING:
    from app.intelligence.query_intent import QueryIntent


@dataclass(frozen=True)
class RetrievalPlan:
    classification: QueryClassification
    channels: tuple[str, ...]
    run_dense: bool
    run_graph: bool
    run_map: bool
    run_zoekt: bool
    allow_iterative: bool
    run_event_resolver: bool = False
    pack_token_budget: int = 6000
    notes: tuple[str, ...] = field(default_factory=tuple)
    intent: Any | None = None  # QueryIntent | None


# Cheap deterministic channels always considered first.
_ALWAYS = ("exact", "path", "lexical", "sparse")


def plan_retrieval(
    query: str,
    *,
    mode: str = "hybrid",
    disabled_channels: set[str] | None = None,
    channel_weights: dict[str, float] | None = None,
    intent: QueryIntent | None = None,
) -> RetrievalPlan:
    base = classify_query(query)
    if intent is not None:
        classification = QueryClassification(
            query_class=intent.query_class,
            confidence=intent.confidence,
            weights=_weights_for(intent.query_class),
            identifiers=intent.entities or base.identifiers,
            paths=base.paths,
        )
    else:
        classification = base

    disabled = {c.lower() for c in (disabled_channels or set())}
    if "bm25" in disabled:
        disabled.add("sparse")
    if "sparse" in disabled:
        disabled.add("bm25")

    weights = channel_weights or classification.weights
    qc = classification.query_class

    channels: list[str] = [c for c in _ALWAYS if c not in disabled]
    run_zoekt = (
        mode in {"lexical", "hybrid", "semantic"}
        and "zoekt" not in disabled
        and "exact_code" not in disabled
        and float(weights.get("exact_code", 0)) > 0
    )
    if run_zoekt:
        channels.append("exact_code")

    run_dense = (
        mode in {"hybrid", "semantic"}
        and "dense" not in disabled
        and float(weights.get("dense", 0)) > 0
    )
    if mode == "semantic" and "dense" not in disabled:
        run_dense = True
    if run_dense:
        channels.append("dense")

    run_graph = (
        mode == "hybrid"
        and "graph" not in disabled
        and float(weights.get("graph", 0)) > 0
        and qc
        in {
            QueryClass.FEATURE,
            QueryClass.ARCHITECTURE,
            QueryClass.GENERAL,
            QueryClass.STACK_TRACE,
            QueryClass.EVENT_TEMPORAL,
        }
    )
    if run_graph:
        channels.append("graph")

    run_map = (
        mode in {"hybrid", "semantic"}
        and "map" not in disabled
        and float(weights.get("map", 0)) > 0
    )
    if run_map:
        channels.append("map")

    run_event_resolver = qc in {QueryClass.EVENT_TEMPORAL, QueryClass.STACK_TRACE}
    if intent is not None and intent.needs_logs:
        run_event_resolver = True

    allow_iterative = mode == "hybrid"

    budget = {
        QueryClass.IDENTIFIER: 3500,
        QueryClass.CONFIG: 4500,
        QueryClass.STACK_TRACE: 5000,
        QueryClass.EVENT_TEMPORAL: 6500,
        QueryClass.FEATURE: 6500,
        QueryClass.ARCHITECTURE: 7000,
        QueryClass.GENERAL: 6000,
    }.get(qc, 6000)

    notes: list[str] = []
    if qc == QueryClass.IDENTIFIER:
        notes.append("Prefer exact/path/lexical before dense")
    if qc == QueryClass.ARCHITECTURE:
        notes.append("Emphasize graph + repository map")
    if qc == QueryClass.EVENT_TEMPORAL or (intent is not None and intent.needs_logs):
        notes.append("Route to Event Resolver for live log context")
    if intent is not None and intent.action == "clarify":
        notes.append("Intent gate: clarifying question required")
    if allow_iterative:
        notes.append("Second-pass retrieval enabled when coverage is low")

    return RetrievalPlan(
        classification=classification,
        channels=tuple(channels),
        run_dense=run_dense,
        run_graph=run_graph,
        run_map=run_map,
        run_zoekt=run_zoekt,
        allow_iterative=allow_iterative,
        run_event_resolver=run_event_resolver,
        pack_token_budget=budget,
        notes=tuple(notes),
        intent=intent,
    )


def plan_to_dict(plan: RetrievalPlan) -> dict[str, Any]:
    out: dict[str, Any] = {
        "query_class": plan.classification.query_class.value,
        "confidence": plan.classification.confidence,
        "channels": list(plan.channels),
        "run_dense": plan.run_dense,
        "run_graph": plan.run_graph,
        "run_map": plan.run_map,
        "run_zoekt": plan.run_zoekt,
        "allow_iterative": plan.allow_iterative,
        "run_event_resolver": plan.run_event_resolver,
        "pack_token_budget": plan.pack_token_budget,
        "notes": list(plan.notes),
        "identifiers": list(plan.classification.identifiers),
        "paths": list(plan.classification.paths),
    }
    if plan.intent is not None and hasattr(plan.intent, "to_dict"):
        out["intent"] = plan.intent.to_dict()
    return out
