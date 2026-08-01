"""Context Assembler — single entrypoint for code + memory + work evidence."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.config import settings
from app.context.concept_expand import expand_query_concepts, expansion_terms
from app.context.confidence import is_low_confidence, score_pack_confidence
from app.context.obligations import (
    ground_obligations,
    plan_obligations_hybrid,
    sanitize_search_terms,
)
from app.core.logging import get_logger
from app.infrastructure.llm_gateway import get_llm_gateway
from app.intelligence.iterative_retrieval import (
    build_expansion_queries,
    heuristic_answerability,
    merge_iterative_hits,
)
from app.intelligence.query_planner import plan_retrieval, plan_retrieval_for_intent
from app.intelligence.services import QueryService
from app.services.chat_memory_service import ChatMemoryService
from app.control.anchors import ensure_anchor_pack_slots, expand_anchor_hits
from app.control.llm_policy import should_skip_answerability_judge
from app.schemas.task_intent import TaskIntent

logger = get_logger(__name__)

_DEFAULT_INSTRUCTIONS = (
    "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. "
    "If evidence is thin or missing, say so explicitly — do not invent modules, "
    "APIs, or architecture. Prefer implementation files over landing/docs."
)

_FAIL_LOUD_INSTRUCTIONS = (
    "EVIDENCE IS INSUFFICIENT. Do NOT invent modules, APIs, mappings, or architecture. "
    "State clearly that Prism evidence does not contain enough detail to answer fully. "
    "List which query entities are uncovered. Only cite file paths/line ranges that appear "
    "in the Prism evidence below. Prefer saying 'unknown from index' over guessing."
)

_MAX_MEMORIES = 5
_MAX_WORK_ITEMS = 4


@dataclass
class AssembledContext:
    query: str
    query_class: str
    symbols: list[dict[str, Any]]
    pack: dict[str, Any]
    memories: list[dict[str, Any]] = field(default_factory=list)
    work_items: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: float = 0.0
    instructions: str = _DEFAULT_INSTRUCTIONS
    expanded_query: str | None = None
    soft_retried: bool = False
    answerability: dict[str, Any] | None = None
    retrieval_trace: dict[str, Any] = field(default_factory=dict)

    def to_retrieved_context(self) -> dict[str, Any]:
        return {
            "symbols": self.symbols,
            "pack": self.pack,
            "memories": self.memories,
            "work_items": self.work_items,
            "warnings": self.warnings,
            "confidence": self.confidence,
            "query_class": self.query_class,
            "expanded_query": self.expanded_query,
            "soft_retried": self.soft_retried,
            "instructions": self.instructions,
            "answerability": self.answerability,
            "retrieval_trace": self.retrieval_trace,
        }


class ContextAssembler:
    """Orchestrates hybrid code retrieval, memory recall, and budget packing."""

    def __init__(
        self,
        *,
        query_service: QueryService,
        memory_service: ChatMemoryService | None = None,
        work_recall_factory: Any | None = None,
    ) -> None:
        self._query = query_service
        self._memory = memory_service
        self._work_recall_factory = work_recall_factory

    async def assemble(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
        limit: int = 12,
        include_memory: bool = True,
        include_work: bool = True,
        db_session: Any | None = None,
        retrieval_mode: str | None = None,
        search_query_override: str | None = None,
        task_intent: Any | None = None,
        disabled_channels: set[str] | None = None,
        max_obligation_searches: int | None = None,
        skip_listwise: bool = False,
        skip_judge: bool = False,
        run_anchor_expansions: bool = False,
    ) -> AssembledContext:
        from app.control.llm_policy import should_skip_answerability_judge

        started = time.perf_counter()
        mode = (retrieval_mode or "exact").strip().lower()
        knobs = None
        if task_intent is not None:
            plan, knobs = plan_retrieval_for_intent(
                query,
                task_kind=task_intent.kind.value,
                blast_radius=task_intent.blast_radius.value,
                retrieval_mode=mode,
            )
            disabled = set(knobs.disabled_channels)
            if knobs.skip_listwise or skip_listwise:
                disabled.add("listwise")
            if disabled_channels:
                disabled |= {c.lower() for c in disabled_channels}
            pack_budget = int(knobs.pack_token_budget or plan.pack_token_budget or 6000)
            max_searches = int(
                max_obligation_searches
                if max_obligation_searches is not None
                else knobs.max_obligation_searches
            )
            run_anchors = bool(run_anchor_expansions or knobs.run_anchor_expansions)
            skip_judge_flag = bool(skip_judge or knobs.skip_judge_if_confident)
            search_mode = knobs.search_mode
            force_graph = bool(knobs.force_graph)
            force_map = bool(knobs.force_map)
        else:
            plan = plan_retrieval(query)
            disabled = {c.lower() for c in (disabled_channels or set())}
            if skip_listwise:
                disabled.add("listwise")
            pack_budget = int(plan.pack_token_budget or 6000)
            if mode == "anchors":
                pack_budget = max(pack_budget, 4500)
            max_searches = int(
                max_obligation_searches
                if max_obligation_searches is not None
                else max(1, int(settings.retrieval_obligation_max_searches))
            )
            run_anchors = bool(run_anchor_expansions or mode == "anchors")
            skip_judge_flag = bool(skip_judge)
            search_mode = "hybrid"
            force_graph = mode == "anchors"
            force_map = mode == "anchors"

        query_class = plan.classification.query_class.value
        expanded = expand_query_concepts(query)
        search_query = expanded if expanded != query.strip() else query
        if search_query_override and str(search_query_override).strip():
            search_query = str(search_query_override).strip()
        llm_plan_ms = 0
        plan_started = time.perf_counter()
        obl_plan = await plan_obligations_hybrid(query, query_class=query_class)
        llm_plan_ms = int((time.perf_counter() - plan_started) * 1000)
        if obl_plan.source == "heuristic":
            llm_plan_ms = 0
        trace: dict[str, Any] = {
            "version": 2,
            "query": query,
            "search_query": search_query,
            "retrieval_mode": mode,
            "query_class": query_class,
            "disabled_channels": sorted(disabled),
            "max_obligation_searches": max_searches,
            "run_anchor_expansions": run_anchors,
            "obligation_source": obl_plan.source,
            "llm_plan_ms": llm_plan_ms,
            "early_exit": None,
            "forced_pack_slots": 0,
            "pack_tokens_est": 0,
            "intent_knobs": list(knobs.notes) if knobs else [],
            "obligations": [
                {
                    "id": o.id,
                    "description": o.description,
                    "search_terms": list(o.search_terms),
                    "path_hints": list(o.path_hints),
                }
                for o in obl_plan.obligations
            ],
            "rounds": [],
            "pins": [],
            "definitions": [],
            "timings_ms": {},
        }

        raw_hits = await self._query.search(
            project_id,
            search_query,
            limit=max(limit, 12),
            mode=search_mode,
            disabled_channels=disabled or None,
            force_graph=force_graph,
            force_map=force_map,
        )

        if run_anchors:
            raw_hits = await expand_anchor_hits(
                query_service=self._query,
                project_id=project_id,
                query=query,
                seed_hits=raw_hits,
                limit=limit,
                disabled_channels=disabled or None,
                max_expansions=6,
                force_graph=force_graph,
                force_map=force_map,
            )

        reserve = int(getattr(settings, "retrieval_obligation_reserve_slots", 6) or 6)

        obligation_hits: list[dict[str, Any]] = []
        if llm_plan_ms:
            max_searches = max(2, min(max_searches, max(max_searches // 2, 2)))
        if settings.retrieval_obligation_loop_enabled and obl_plan.obligations and max_searches > 0:
            obligation_queries = obl_plan.all_search_queries(
                limit_per=2, coverage_first=True
            )[:max_searches]
            trace["obligation_searches"] = obligation_queries
            trace["obligation_intent"] = getattr(obl_plan, "intent", "impl")
            for oq in obligation_queries:
                if time.perf_counter() - started > (settings.retrieval_llm_budget_ms / 1000.0) * 0.55:
                    break
                more = await self._query.search(
                    project_id,
                    oq,
                    limit=max(8, limit // 2),
                    mode=search_mode,
                    disabled_channels=disabled or None,
                    force_graph=force_graph,
                    force_map=force_map,
                )
                for hit in more:
                    channels = set(hit.get("match_channels") or [])
                    channels.add("obligation")
                    hit = dict(hit)
                    hit["match_channels"] = sorted(channels)
                    hit["obligation_query"] = oq
                    obligation_hits.append(hit)

        if obligation_hits:
            raw_hits = merge_iterative_hits(
                raw_hits,
                obligation_hits,
                limit=max(limit * 4, 48),
                secondary_boost=1.05,
            )

        primary_hits, definition_hits = _split_zones(
            raw_hits,
            limit=max(limit, 12),
            reserve_obligation=reserve,
        )
        pack = self._query.pack_context(
            project_id,
            query,
            primary_hits,
            token_budget=pack_budget,
            definition_hits=definition_hits,
            obligation_plan=obl_plan,
        )
        if run_anchors:
            pack = ensure_anchor_pack_slots(pack)
            trace["forced_pack_slots"] = int(
                (pack.get("coverage") or {}).get("forced_anchor_slots") or 0
            )

        prelim_conf, _ = score_pack_confidence(
            primary_hits,
            pack=pack,
            query=query,
            answerability=None,
        )
        if should_skip_answerability_judge(
            intent=task_intent,
            query_class=query_class,
            confidence=prelim_conf,
            knobs_skip=skip_judge_flag,
        ):
            answer = {
                "answerable": prelim_conf >= 0.7,
                "missing_entities": [],
                "followup_searches": [],
                "source": "skip_judge_policy",
                "hop_ratio": 1.0,
            }
            trace["early_exit"] = "skip_judge_policy"
        else:
            answer = await self._judge(
                query, primary_hits + definition_hits, pack, obl_plan=obl_plan
            )
        pack = self._apply_coverage(pack, answer)
        confidence, conf_warnings = score_pack_confidence(
            primary_hits,
            pack=pack,
            query=query,
            answerability=answer,
        )
        soft_retried = False
        rounds_used = 0
        llm_budget_ms = settings.retrieval_llm_budget_ms
        if llm_plan_ms:
            llm_budget_ms = max(4000, llm_budget_ms - llm_plan_ms)
        deadline = started + (llm_budget_ms / 1000.0)

        max_rounds = (
            settings.retrieval_answerability_max_rounds
            if settings.retrieval_answerability_enabled
            else 0
        )
        hop_ratio = float(answer.get("hop_ratio") or 0.0)
        if settings.retrieval_early_exit_enabled and (
            (
                answer.get("answerable")
                and not is_low_confidence(confidence)
            )
            or (hop_ratio >= 0.85 and not is_low_confidence(confidence))
            or trace.get("early_exit") == "skip_judge_policy"
        ):
            if not trace.get("early_exit"):
                trace["early_exit"] = "round0_sufficient"
            max_rounds = 0

        while (
            rounds_used < max_rounds
            and not answer.get("answerable")
            and time.perf_counter() < deadline
        ):
            rounds_used += 1
            expansions = build_expansion_queries(
                primary_hits,
                original_query=query,
                limit=4,
                missing_entities=list(answer.get("missing_entities") or []),
                followup_searches=list(answer.get("followup_searches") or []),
            )
            expansions = sanitize_search_terms(expansions, limit=6) or expansions
            if not expansions:
                terms = sanitize_search_terms(expansion_terms(query), limit=4)
                expansions = terms or [search_query]

            secondary: list[dict[str, Any]] = []
            for expansion in expansions:
                if time.perf_counter() >= deadline:
                    break
                more = await self._query.search(
                    project_id,
                    expansion,
                    limit=max(limit, 12),
                    mode=search_mode,
                    disabled_channels=disabled or None,
                    force_graph=force_graph,
                    force_map=force_map,
                )
                secondary.extend(more)

            if not secondary:
                trace["rounds"].append(
                    {
                        "round": rounds_used,
                        "expansions": expansions,
                        "new_hits": 0,
                        "stop": "no_new_evidence",
                    }
                )
                break

            merged = merge_iterative_hits(
                primary_hits + definition_hits,
                secondary,
                limit=max(limit * 3, 36),
                secondary_boost=0.95,
            )
            primary_hits, definition_hits = _split_zones(
                merged,
                limit=max(limit, 12),
                reserve_obligation=reserve,
            )
            pack = self._query.pack_context(
                project_id,
                query,
                primary_hits,
                token_budget=pack_budget,
                definition_hits=definition_hits,
                obligation_plan=obl_plan,
            )
            answer = await self._judge(
                query, primary_hits + definition_hits, pack, obl_plan=obl_plan
            )
            pack = self._apply_coverage(pack, answer)
            confidence, conf_warnings = score_pack_confidence(
                primary_hits,
                pack=pack,
                query=query,
                answerability=answer,
            )
            soft_retried = True
            search_query = expansions[0]
            trace["rounds"].append(
                {
                    "round": rounds_used,
                    "expansions": expansions,
                    "new_hits": len(secondary),
                    "answerable": bool(answer.get("answerable")),
                    "missing": list(answer.get("missing_entities") or [])[:8],
                    "uncovered_obligations": [
                        u.get("id") for u in (answer.get("uncovered_obligations") or [])
                    ][:6],
                }
            )
            if answer.get("answerable") and not is_low_confidence(confidence):
                break

        # Legacy soft retry when answerability disabled / still low confidence.
        if (
            not settings.retrieval_answerability_enabled
            and is_low_confidence(confidence)
            and not soft_retried
        ):
            terms = sanitize_search_terms(expansion_terms(query), limit=6)
            retry_q = (
                f"{query} {' '.join(terms)}".strip()
                if terms
                else expand_query_concepts(query, max_extra_terms=12)
            )
            if retry_q.lower() != search_query.lower():
                retry_hits = await self._query.search(
                    project_id,
                    retry_q,
                    limit=max(limit, 12),
                    mode=search_mode,
                    disabled_channels=disabled or None,
                    force_graph=force_graph,
                    force_map=force_map,
                )
                if retry_hits:
                    merged = merge_iterative_hits(
                        primary_hits, retry_hits, limit=max(limit * 2, 24), secondary_boost=0.95
                    )
                    primary_hits, definition_hits = _split_zones(
                        merged,
                        limit=max(limit, 12),
                        reserve_obligation=reserve,
                    )
                    pack = self._query.pack_context(
                        project_id,
                        query,
                        primary_hits,
                        token_budget=pack_budget,
                        definition_hits=definition_hits,
                        obligation_plan=obl_plan,
                    )
                    answer = await self._judge(
                        query, primary_hits + definition_hits, pack, obl_plan=obl_plan
                    )
                    pack = self._apply_coverage(pack, answer)
                    confidence, conf_warnings = score_pack_confidence(
                        primary_hits,
                        pack=pack,
                        query=query,
                        answerability=answer,
                    )
                    soft_retried = True
                    search_query = retry_q

        # Align symbols with pack primary order (lost-in-the-middle: best first).
        symbols = _symbols_from_pack(pack, primary_hits, limit=max(limit, 8))
        memories: list[dict[str, Any]] = []
        if include_memory and self._memory is not None:
            try:
                memories = await self._recall_memories(
                    user_id=user_id, project_id=project_id, query=query
                )
            except Exception as exc:
                logger.warning("assembler.memory_failed", error=str(exc))

        work_items: list[dict[str, Any]] = []
        if include_work and self._work_recall_factory is not None and db_session is not None:
            try:
                work_items = await self._fetch_work(
                    db_session, project_id=project_id, user_id=user_id, query=query
                )
            except Exception as exc:
                logger.warning("assembler.work_failed", error=str(exc))

        warnings = list(pack.get("warnings") or []) + conf_warnings
        if soft_retried:
            warnings.append("Iteratively expanded retrieval based on answerability/coverage")
        if obl_plan.obligations and answer.get("uncovered_obligations"):
            warnings.append(
                "Uncovered obligations: "
                + ", ".join(
                    u.get("id") or u.get("description") or "?"
                    for u in (answer.get("uncovered_obligations") or [])[:6]
                )
            )
        if memories:
            pack = dict(pack)
            pack["memories"] = memories[:_MAX_MEMORIES]
        if work_items:
            pack = dict(pack)
            pack["work_items"] = work_items[:_MAX_WORK_ITEMS]

        instructions = _DEFAULT_INSTRUCTIONS
        if is_low_confidence(confidence) or not answer.get("answerable", True):
            missing = ", ".join((answer.get("missing_entities") or [])[:6]) or "key entities"
            instructions = f"{_FAIL_LOUD_INSTRUCTIONS} Uncovered: {missing}."

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        trace["timings_ms"]["assemble"] = elapsed_ms
        trace["confidence"] = confidence
        trace["answerability"] = answer
        trace["forced_pack_slots"] = int((pack.get("coverage") or {}).get("forced_slots") or 0)
        trace["pack_tokens_est"] = int(pack.get("token_estimate") or 0)
        if soft_retried and not trace.get("early_exit"):
            if answer.get("answerable") and not is_low_confidence(confidence):
                trace["early_exit"] = "after_iteration_sufficient"
        trace["pins"] = [
            {
                "path": h.get("file_path"),
                "name": h.get("qualified_name") or h.get("name"),
                "channels": h.get("match_channels"),
            }
            for h in primary_hits
            if "literal_pin" in (h.get("match_channels") or [])
        ][:8]
        trace["definitions"] = [
            {
                "path": h.get("file_path"),
                "name": h.get("qualified_name") or h.get("name"),
                "reason": h.get("definition_reason"),
            }
            for h in definition_hits[:8]
        ]
        trace["channel_diagnostics"] = [
            {
                "name": h.get("qualified_name") or h.get("name"),
                "path": h.get("file_path"),
                "channels": h.get("match_channels"),
                "channel_scores": h.get("channel_scores"),
                "channel_ranks": h.get("channel_ranks"),
                "score": h.get("score"),
            }
            for h in primary_hits[:12]
        ]
        pack_hash = hashlib.sha256(
            json.dumps(
                {
                    "primary": [
                        (p.get("file_path"), p.get("start_line"), p.get("end_line"))
                        for p in (pack.get("primary_evidence") or [])
                    ],
                    "defs": [
                        (p.get("file_path"), p.get("start_line"), p.get("end_line"))
                        for p in (pack.get("definitions") or [])
                    ],
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:16]
        trace["pack_hash"] = pack_hash

        logger.info(
            "assembler.done",
            project_id=str(project_id),
            query_class=query_class,
            hit_count=len(primary_hits),
            definition_count=len(definition_hits),
            confidence=confidence,
            soft_retried=soft_retried,
            answerable=bool(answer.get("answerable")),
            obligations=len(obl_plan.obligations),
            pack_hash=pack_hash,
            elapsed_ms=elapsed_ms,
            memory_count=len(memories),
            work_count=len(work_items),
            expansion_terms=expansion_terms(query)[:6],
        )

        return AssembledContext(
            query=query,
            query_class=query_class,
            symbols=symbols,
            pack=pack,
            memories=memories[:_MAX_MEMORIES],
            work_items=work_items[:_MAX_WORK_ITEMS],
            warnings=list(dict.fromkeys(warnings)),
            confidence=confidence,
            instructions=instructions,
            expanded_query=search_query if search_query != query else None,
            soft_retried=soft_retried,
            answerability=answer,
            retrieval_trace=trace,
        )

    async def _recall_memories(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        query: str,
    ) -> list[dict[str, Any]]:
        """Prefer verified facts; exclude fail-loud / low-confidence episode dumps."""
        facts: list[dict[str, Any]] = []
        if hasattr(self._memory, "search_facts"):
            facts = await self._memory.search_facts(
                user_id=user_id,
                project_id=project_id,
                query=query,
                limit=2,
            )
            facts = [
                {"kind": "fact", **f}
                for f in facts
                if _fact_is_usable(f.get("fact_text") or f.get("text"), file_path=f.get("file_path"))
            ]

        episodes: list[dict[str, Any]] = []
        if hasattr(self._memory, "search"):
            raw = await self._memory.search(
                user_id=user_id,
                project_id=project_id,
                query=query,
                limit=_MAX_MEMORIES * 2,
            )
            for ep in raw:
                if not _episode_is_usable(ep):
                    continue
                # Strip bulky prior answers — keep short query pointer only.
                trimmed = {
                    "kind": ep.get("kind") or "episode",
                    "session_id": ep.get("session_id"),
                    "score": ep.get("score"),
                    "provider": ep.get("provider"),
                    "query_text": (ep.get("query_text") or "")[:200],
                    "response_summary": _safe_memory_snippet(ep.get("response_summary")),
                    "completed_at": ep.get("completed_at"),
                }
                episodes.append(trimmed)

        # Facts first, then compact episodes.
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in facts + episodes:
            key = (item.get("fact_text") or item.get("response_summary") or item.get("query_text") or "")[
                :120
            ].lower()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= _MAX_MEMORIES:
                break
        return merged

    async def _judge(
        self,
        query: str,
        hits: list[dict[str, Any]],
        pack: dict[str, Any],
        *,
        obl_plan: Any | None = None,
    ) -> dict[str, Any]:
        # Obligation grounding is authoritative when a checklist exists.
        if obl_plan is not None and getattr(obl_plan, "obligations", None):
            grounded = ground_obligations(obl_plan, hits, pack=pack)
            # Optionally consult LLM, but never let English prose follow-ups through,
            # and never flip answerable=True when obligations remain uncovered.
            if settings.retrieval_answerability_enabled:
                try:
                    gateway = get_llm_gateway()
                    if gateway is not None and gateway.is_configured():
                        judged = await gateway.judge_answerability(
                            query,
                            [
                                {
                                    "file_path": h.get("file_path"),
                                    "qualified_name": h.get("qualified_name") or h.get("name"),
                                    "start_line": h.get("chunk_start_line") or h.get("start_line"),
                                    "end_line": h.get("chunk_end_line") or h.get("end_line"),
                                    "chunk_text": h.get("chunk_text") or h.get("body_snippet"),
                                    "name": h.get("name"),
                                }
                                for h in hits[:16]
                            ],
                            obligations=[
                                {
                                    "id": o.id,
                                    "description": o.description,
                                    "search_terms": list(o.search_terms),
                                }
                                for o in obl_plan.obligations
                            ],
                        )
                        if judged.get("reason") != "llm_unavailable":
                            llm_follow = sanitize_search_terms(
                                list(judged.get("followup_searches") or [])
                                + list(judged.get("missing_entities") or []),
                                limit=12,
                            )
                            grounded["followup_searches"] = list(
                                dict.fromkeys(
                                    list(grounded.get("followup_searches") or []) + llm_follow
                                )
                            )[:12]
                            # Merge grounded entity labels for diagnostics only.
                            for ent in judged.get("grounded_entities") or []:
                                if is_searchable_or_keep(ent) and ent not in grounded["grounded_entities"]:
                                    grounded["grounded_entities"].append(str(ent))
                            grounded["llm_reason"] = judged.get("reason")
                            grounded["source"] = "obligation+llm"
                            # Hard rule: uncovered obligations => not answerable.
                            # LLM may NOT override proof success to fail-loud.
                            if grounded.get("uncovered_obligations"):
                                grounded["answerable"] = False
                            elif judged.get("answerable") is True and not grounded.get(
                                "uncovered_obligations"
                            ):
                                grounded["answerable"] = True
                            # Ignore LLM answerable=False when all obligations grounded.
                except Exception as exc:
                    logger.warning("assembler.answerability_failed", error=str(exc))
            return grounded

        heuristic = heuristic_answerability(query, hits, pack=pack)
        result = {
            "answerable": heuristic.answerable,
            "grounded_entities": heuristic.grounded_entities,
            "missing_entities": sanitize_search_terms(heuristic.missing_entities, limit=12)
            or heuristic.missing_entities,
            "followup_searches": sanitize_search_terms(heuristic.followup_searches, limit=12)
            or heuristic.followup_searches,
            "reason": heuristic.reason,
            "source": heuristic.source,
        }
        if not settings.retrieval_answerability_enabled:
            return result
        try:
            gateway = get_llm_gateway()
            if gateway is not None and gateway.is_configured():
                judged = await gateway.judge_answerability(
                    query,
                    [
                        {
                            "file_path": h.get("file_path"),
                            "qualified_name": h.get("qualified_name") or h.get("name"),
                            "start_line": h.get("chunk_start_line") or h.get("start_line"),
                            "end_line": h.get("chunk_end_line") or h.get("end_line"),
                            "chunk_text": h.get("chunk_text") or h.get("body_snippet"),
                            "name": h.get("name"),
                        }
                        for h in hits[:16]
                    ],
                )
                if judged.get("reason") != "llm_unavailable":
                    judged["source"] = "llm"
                    judged["followup_searches"] = sanitize_search_terms(
                        list(judged.get("followup_searches") or []), limit=12
                    )
                    judged["missing_entities"] = sanitize_search_terms(
                        list(judged.get("missing_entities") or []), limit=12
                    ) or list(judged.get("missing_entities") or [])
                    return judged
        except Exception as exc:
            logger.warning("assembler.answerability_failed", error=str(exc))
        return result

    @staticmethod
    def _apply_coverage(pack: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
        pack = dict(pack)
        coverage = dict(pack.get("coverage") or {})
        coverage["grounded_entities"] = list(answer.get("grounded_entities") or [])
        coverage["uncovered_entities"] = list(answer.get("missing_entities") or [])
        coverage["answerable"] = bool(answer.get("answerable"))
        coverage["grounded_obligations"] = list(answer.get("grounded_obligations") or [])
        coverage["uncovered_obligations"] = list(answer.get("uncovered_obligations") or [])
        pack["coverage"] = coverage
        return pack

    async def _fetch_work(
        self,
        db_session: Any,
        *,
        project_id: UUID,
        user_id: UUID,
        query: str,
    ) -> list[dict[str, Any]]:
        recall = self._work_recall_factory(db_session)
        work_key = _extract_work_key(query)
        if not work_key and not _looks_like_work_query(query):
            return []
        snapshot = await recall.build_snapshot(
            project_id,
            user_id=str(user_id),
            work_key=work_key,
            message=query if not work_key else None,
        )
        items: list[dict[str, Any]] = []
        entity = snapshot.get("entity") or snapshot.get("anchor") or {}
        if entity:
            items.append(
                {
                    "kind": "work_entity",
                    "key": entity.get("key") or entity.get("external_id"),
                    "title": entity.get("title") or entity.get("summary"),
                    "status": entity.get("status"),
                    "url": entity.get("url"),
                }
            )
        for target in (snapshot.get("ranked_targets") or snapshot.get("code_targets") or [])[:3]:
            items.append(
                {
                    "kind": "work_code_target",
                    "file_path": target.get("file_path") or target.get("path"),
                    "score": target.get("score"),
                    "reason": target.get("reason") or target.get("source"),
                }
            )
        return items


_MAX_CODE_CHARS = 1200


def is_searchable_or_keep(term: str) -> bool:
    from app.context.obligations import is_searchable_term

    return is_searchable_term(str(term)) or (":" in str(term) and len(str(term)) < 64)


def _episode_is_usable(ep: dict[str, Any]) -> bool:
    """Drop fail-loud / low-confidence prior sessions that pollute packs."""
    ctx = ep.get("retrieved_context") or {}
    if not isinstance(ctx, dict):
        return False
    confidence = ctx.get("confidence")
    answerability = ctx.get("answerability") or {}
    if isinstance(confidence, (int, float)) and float(confidence) < 0.45:
        return False
    if answerability.get("answerable") is False:
        return False
    instructions = (ctx.get("instructions") or "").upper()
    if "EVIDENCE IS INSUFFICIENT" in instructions or "INSUFFICIENT" in instructions:
        return False
    summary = (ep.get("response_summary") or "").lower()
    if any(
        needle in summary
        for needle in (
            "does not contain enough",
            "evidence is insufficient",
            "unknown from index",
            "i don't have enough",
            "cannot determine from",
        )
    ):
        return False
    return True


def _safe_memory_snippet(text: str | None, *, limit: int = 220) -> str:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    return cleaned[:limit]


def _split_zones(
    hits: list[dict[str, Any]],
    *,
    limit: int,
    reserve_obligation: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split hits into primary + definition zones with reserved obligation slots.

    Obligation-channel hits get reserved primary slots so merge survivors cannot
    be entirely displaced by dense landing noise.
    """
    primary: list[dict[str, Any]] = []
    definitions: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _key(h: dict[str, Any]) -> str:
        return str(h.get("hit_id") or h.get("symbol_id") or h.get("chunk_id") or id(h))

    def _is_noise(h: dict[str, Any]) -> bool:
        path = (h.get("file_path") or "").replace("\\", "/").lower()
        return any(
            n in path
            for n in (
                "/landing/",
                "/marketing/",
                "next.config",
                "/apps/admin",
                "howitworks",
            )
        )

    # Reserve diverse obligation hits first (skip obvious landing noise).
    if reserve_obligation > 0:
        reserved = [
            h
            for h in hits
            if "obligation" in (h.get("match_channels") or []) and not _is_noise(h)
        ]
        per_file: dict[str, int] = {}
        for h in reserved:
            if len(primary) >= min(reserve_obligation, limit):
                break
            key = _key(h)
            if key in seen:
                continue
            path = h.get("file_path") or ""
            if per_file.get(path, 0) >= 2:
                continue
            primary.append(h)
            seen.add(key)
            per_file[path] = per_file.get(path, 0) + 1

    for h in hits:
        key = _key(h)
        if key in seen:
            continue
        if h.get("_zone") == "definitions":
            definitions.append(h)
            seen.add(key)
        elif len(primary) < limit:
            if _is_noise(h) and len(primary) < limit - 1:
                # Defer noise — only fill leftover slots later.
                continue
            primary.append(h)
            seen.add(key)
        elif "definition" in (h.get("match_channels") or []):
            definitions.append(h)
            seen.add(key)

    # Fill remaining primary slots from deferred noise only if underfilled.
    if len(primary) < limit:
        for h in hits:
            if len(primary) >= limit:
                break
            key = _key(h)
            if key in seen:
                continue
            if h.get("_zone") == "definitions":
                continue
            primary.append(h)
            seen.add(key)

    return primary, definitions


def _fact_is_usable(text: str | None, *, file_path: str | None = None) -> bool:
    """Reject essay dumps / fail-loud residue masquerading as verified facts."""
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) < 12:
        return False
    lower = cleaned.lower()
    bad = (
        "evidence is insufficient",
        "does not contain enough",
        "unknown from index",
        "based only on the provided",
        "based on the provided prism",
        "i don't have enough",
        "cannot determine from",
        "prism evidence",
        "partially observable",
    )
    if any(n in lower for n in bad):
        return False
    # Uncited long answers are episode dumps, not facts.
    if not file_path and (len(cleaned) > 280 or cleaned.count(".") >= 3):
        return False
    return True


def _compact_symbol(hit: dict[str, Any]) -> dict[str, Any]:
    qualified_name = hit.get("qualified_name") or hit.get("file_path") or "unknown"
    start_line = hit.get("chunk_start_line") or hit.get("start_line")
    end_line = hit.get("chunk_end_line") or hit.get("end_line")
    lines = f"{start_line}-{end_line}" if start_line is not None and end_line is not None else "?"
    code = hit.get("chunk_text") or hit.get("body_snippet")
    if code:
        code = code[:_MAX_CODE_CHARS]
    return {
        "qualified_name": qualified_name,
        "file_path": hit.get("file_path") or "unknown",
        "lines": lines,
        "signature": hit.get("signature"),
        "summary": (hit.get("summary") or "")[:200] or None,
        "code": code,
        "score": hit.get("score"),
        "match_channels": hit.get("match_channels"),
        "channel_scores": hit.get("channel_scores"),
        "kind": hit.get("kind"),
    }


def _symbols_from_pack(
    pack: dict[str, Any],
    hits: list[dict[str, Any]],
    *,
    limit: int,
) -> list[dict[str, Any]]:
    """Emit compact symbols in pack primary order so formatter matches pack."""
    by_key: dict[str, dict[str, Any]] = {}
    for h in hits:
        key = str(
            h.get("hit_id")
            or h.get("chunk_id")
            or h.get("symbol_id")
            or f"{h.get('file_path')}:{h.get('start_line')}"
        )
        by_key[key] = h
        # Also index by path:lines for pack entries.
        fp = h.get("file_path")
        sl = h.get("chunk_start_line") or h.get("start_line")
        el = h.get("chunk_end_line") or h.get("end_line")
        if fp is not None:
            by_key[f"{fp}:{sl}-{el}"] = h

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pe in (pack.get("primary_evidence") or [])[:limit]:
        key = str(
            pe.get("chunk_id")
            or pe.get("symbol_id")
            or f"{pe.get('file_path')}:{pe.get('start_line')}"
        )
        alt = f"{pe.get('file_path')}:{pe.get('start_line')}-{pe.get('end_line')}"
        hit = by_key.get(key) or by_key.get(alt)
        if hit is None:
            # Synthesize from pack entry (already extractively trimmed).
            hit = {
                "qualified_name": pe.get("qualified_name"),
                "file_path": pe.get("file_path"),
                "chunk_start_line": pe.get("start_line"),
                "chunk_end_line": pe.get("end_line"),
                "chunk_text": pe.get("chunk_text"),
                "signature": pe.get("signature"),
                "score": pe.get("score"),
                "match_channels": pe.get("match_channels"),
                "channel_scores": pe.get("channel_scores"),
                "kind": pe.get("kind"),
            }
        sid = key
        if sid in seen:
            continue
        seen.add(sid)
        compact = _compact_symbol(hit)
        # Prefer pack's trimmed chunk when present.
        if pe.get("chunk_text"):
            compact["code"] = str(pe["chunk_text"])[:_MAX_CODE_CHARS]
        out.append(compact)
    if not out:
        return [_compact_symbol(h) for h in hits[:limit]]
    return out


def _extract_work_key(query: str) -> str | None:
    import re

    match = re.search(r"\b([A-Z][A-Z0-9]+-\d+)\b", query or "")
    return match.group(1) if match else None


def _looks_like_work_query(query: str) -> bool:
    q = (query or "").lower()
    needles = ("jira", "ticket", "issue", "sprint", "epic", "story", "bug ", "incident")
    return any(n in q for n in needles)
