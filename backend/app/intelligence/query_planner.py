"""Task-aware query planning for cheap-first multi-channel retrieval."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.intelligence.query_classify import QueryClass, QueryClassification, classify_query


@dataclass(frozen=True)
class RetrievalPlan:
    classification: QueryClassification
    channels: tuple[str, ...]
    run_dense: bool
    run_graph: bool
    run_map: bool
    run_zoekt: bool
    allow_iterative: bool
    pack_token_budget: int = 6000
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class IntentRetrievalKnobs:
    """Control-plane knobs bridging TaskIntent → assembler/search."""

    disabled_channels: frozenset[str] = field(default_factory=frozenset)
    max_obligation_searches: int = 12
    pack_token_budget: int | None = None
    search_mode: str = "hybrid"
    skip_listwise: bool = False
    skip_judge_if_confident: bool = False
    run_anchor_expansions: bool = False
    force_graph: bool = False
    force_map: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)


# Cheap deterministic channels always considered first.
_ALWAYS = ("exact", "path", "lexical", "sparse")


def knobs_for_task_intent(
    *,
    task_kind: str,
    blast_radius: str = "medium",
    retrieval_mode: str | None = None,
) -> IntentRetrievalKnobs:
    """Map control-plane TaskIntent fields onto retrieval knobs (no schema import)."""
    kind = (task_kind or "explain").strip().lower()
    blast = (blast_radius or "medium").strip().lower()
    mode = (retrieval_mode or "").strip().lower()

    if kind == "locate" or (mode == "exact" and kind in {"locate"}):
        disabled = frozenset({"dense", "listwise"})
        return IntentRetrievalKnobs(
            disabled_channels=disabled,
            max_obligation_searches=2,
            pack_token_budget=3500,
            search_mode="hybrid",
            skip_listwise=True,
            skip_judge_if_confident=True,
            run_anchor_expansions=False,
            force_graph=False,
            force_map=False,
            notes=("exact-heavy locate: cap obligations, skip dense/listwise",),
        )

    if kind == "fix" or mode == "exact" and kind == "fix":
        disabled = frozenset({"listwise"} if blast == "tiny" else frozenset())
        return IntentRetrievalKnobs(
            disabled_channels=disabled,
            max_obligation_searches=4 if blast == "tiny" else 6,
            pack_token_budget=4500 if blast == "tiny" else 5500,
            search_mode="hybrid",
            skip_listwise=blast == "tiny",
            skip_judge_if_confident=blast == "tiny",
            run_anchor_expansions=False,
            force_graph=True,
            force_map=False,
            notes=("fix: graph for ripple; modest obligations",),
        )

    if kind in {"explain", "docs", "chore"}:
        return IntentRetrievalKnobs(
            disabled_channels=frozenset({"listwise"}),
            max_obligation_searches=4,
            pack_token_budget=5000,
            search_mode="hybrid",
            skip_listwise=True,
            skip_judge_if_confident=False,
            run_anchor_expansions=False,
            force_graph=True,
            force_map=True,
            notes=("explain/docs: map+graph, smaller dumps",),
        )

    # implement_new / refactor / test / anchors
    return IntentRetrievalKnobs(
        disabled_channels=frozenset(),
        max_obligation_searches=8 if blast != "big" else 12,
        pack_token_budget=6500 if blast != "big" else 7500,
        search_mode="hybrid",
        skip_listwise=False,
        skip_judge_if_confident=False,
        run_anchor_expansions=True,
        force_graph=True,
        force_map=True,
        notes=("anchors: force graph+map; ARB expansions",),
    )


def plan_retrieval_for_intent(
    query: str,
    *,
    task_kind: str,
    blast_radius: str = "medium",
    retrieval_mode: str | None = None,
    channel_weights: dict[str, float] | None = None,
) -> tuple[RetrievalPlan, IntentRetrievalKnobs]:
    knobs = knobs_for_task_intent(
        task_kind=task_kind,
        blast_radius=blast_radius,
        retrieval_mode=retrieval_mode,
    )
    disabled = set(knobs.disabled_channels)
    if knobs.skip_listwise:
        disabled.add("listwise")
    # Force graph/map by ensuring they are not disabled and weights positive
    weights = dict(channel_weights or {})
    if knobs.force_graph:
        weights["graph"] = max(float(weights.get("graph", 0) or 0), 1.0)
        disabled.discard("graph")
    if knobs.force_map:
        weights["map"] = max(float(weights.get("map", 0) or 0), 1.0)
        disabled.discard("map")

    plan = plan_retrieval(
        query,
        mode=knobs.search_mode,
        disabled_channels=disabled,
        channel_weights=weights or None,
        force_graph=knobs.force_graph,
        force_map=knobs.force_map,
    )
    budget = knobs.pack_token_budget or plan.pack_token_budget
    notes = tuple(list(plan.notes) + list(knobs.notes))
    knobs = IntentRetrievalKnobs(
        disabled_channels=frozenset(disabled),
        max_obligation_searches=knobs.max_obligation_searches,
        pack_token_budget=budget,
        search_mode=knobs.search_mode,
        skip_listwise=knobs.skip_listwise,
        skip_judge_if_confident=knobs.skip_judge_if_confident,
        run_anchor_expansions=knobs.run_anchor_expansions,
        force_graph=knobs.force_graph,
        force_map=knobs.force_map,
        notes=notes,
    )
    return plan, knobs


def plan_retrieval(
    query: str,
    *,
    mode: str = "hybrid",
    disabled_channels: set[str] | None = None,
    channel_weights: dict[str, float] | None = None,
    force_graph: bool = False,
    force_map: bool = False,
) -> RetrievalPlan:
    classification = classify_query(query)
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
        and qc
        not in {
            QueryClass.IDENTIFIER,  # exact/lexical usually enough; dense optional
        }
    )
    # Identifier lookups still allow dense in semantic-only mode.
    if mode == "semantic" and "dense" not in disabled:
        run_dense = True
    if run_dense:
        channels.append("dense")

    run_graph = (
        (
            mode == "hybrid"
            and "graph" not in disabled
            and float(weights.get("graph", 0)) > 0
            and qc
            in {
                QueryClass.FEATURE,
                QueryClass.ARCHITECTURE,
                QueryClass.GENERAL,
                QueryClass.STACK_TRACE,
            }
        )
        or (
            force_graph
            and "graph" not in disabled
            and mode in {"hybrid", "semantic"}
        )
    )
    if run_graph:
        channels.append("graph")

    run_map = (
        (
            mode in {"hybrid", "semantic"}
            and "map" not in disabled
            and float(weights.get("map", 0)) > 0
            and qc in {QueryClass.ARCHITECTURE, QueryClass.FEATURE, QueryClass.GENERAL}
        )
        or (
            force_map
            and "map" not in disabled
            and mode in {"hybrid", "semantic"}
        )
    )
    if run_map:
        channels.append("map")

    allow_iterative = mode == "hybrid" and qc in {
        QueryClass.FEATURE,
        QueryClass.ARCHITECTURE,
        QueryClass.STACK_TRACE,
        QueryClass.GENERAL,
    }
    if force_graph or force_map:
        allow_iterative = mode == "hybrid"

    budget = {
        QueryClass.IDENTIFIER: 3500,
        QueryClass.CONFIG: 4500,
        QueryClass.STACK_TRACE: 5000,
        QueryClass.FEATURE: 6500,
        QueryClass.ARCHITECTURE: 7000,
        QueryClass.GENERAL: 6000,
    }.get(qc, 6000)

    notes: list[str] = []
    if qc == QueryClass.IDENTIFIER:
        notes.append("Prefer exact/path/lexical before dense")
    if qc == QueryClass.ARCHITECTURE:
        notes.append("Emphasize graph + repository map")
    if force_graph:
        notes.append("force_graph from task intent")
    if force_map:
        notes.append("force_map from task intent")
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
        pack_token_budget=budget,
        notes=tuple(notes),
    )


def plan_to_dict(plan: RetrievalPlan) -> dict[str, Any]:
    return {
        "query_class": plan.classification.query_class.value,
        "confidence": plan.classification.confidence,
        "channels": list(plan.channels),
        "run_dense": plan.run_dense,
        "run_graph": plan.run_graph,
        "run_map": plan.run_map,
        "run_zoekt": plan.run_zoekt,
        "allow_iterative": plan.allow_iterative,
        "pack_token_budget": plan.pack_token_budget,
        "notes": list(plan.notes),
        "identifiers": list(plan.classification.identifiers),
        "paths": list(plan.classification.paths),
    }
