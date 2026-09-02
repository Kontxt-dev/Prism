"""LLM-driven multi-turn planning reasoner with tool loop."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.core.logging import get_logger
from app.planning.gateway_prompts import REASONER_PROMPT, REASONER_TOOL_ROUND_PROMPT
from app.planning.grounding import ground_request
from app.planning.ledger import PlanningLedger, change_entry, create_entry, read_entry
from app.planning.planning_decompose import build_planning_brief
from app.planning.planning_tools import PlanningToolExecutor
from app.planning.question_compiler import (
    REGENERATE_ID,
    ensure_regenerate,
    option_implies_paths,
    recommended_first,
    validate_questions,
)
from app.planning.semantic_parse import apply_semantic_parse

logger = get_logger(__name__)

StatusCallback = Callable[[str], Awaitable[None]] | None

_PATH_CITE_RE = re.compile(r"`([^`]+\.\w+)(?::\d+(?:-\d+)?)?`")


@dataclass
class ReasonerResult:
    needs_user_input: bool = False
    questions: list[dict[str, Any]] = field(default_factory=list)
    thin_evidence: bool = False
    confidence: float = 0.0
    facts: list[str] = field(default_factory=list)
    assemble_confidence: float = 0.0


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _forbidden_axes(ledger: PlanningLedger) -> set[str]:
    brief = ledger.progress.get("planning_brief") or {}
    forbidden: set[str] = set()
    if isinstance(brief, dict):
        forbidden |= {str(a) for a in (brief.get("forbidden_axes") or []) if a}
    from app.planning.repo_profile import repo_profile_decided_axes

    profile = ledger.progress.get("repo_profile") or {}
    forbidden |= repo_profile_decided_axes(profile if isinstance(profile, dict) else None)
    return forbidden


def _filter_facts(facts: list[Any], indexed: set[str]) -> list[str]:
    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    out: list[str] = []
    for fact in facts or []:
        text = str(fact or "").strip()
        if not text:
            continue
        cited = [_norm(m.group(1)) for m in _PATH_CITE_RE.finditer(text)]
        if cited and any(p not in indexed_n for p in cited):
            continue
        out.append(text)
    return out


def _apply_change_set_draft(ledger: PlanningLedger, draft: dict[str, Any] | None, indexed: set[str]) -> None:
    if not isinstance(draft, dict):
        return
    cs = ledger.task_ledger.setdefault("change_set", {"modify": [], "create": [], "wire": [], "read": []})
    for bucket in ("modify", "create", "wire", "read"):
        cs[bucket] = []
    indexed_n = {_norm(p) for p in indexed if _norm(p)}

    for entry in draft.get("modify") or []:
        if isinstance(entry, str):
            path = _norm(entry)
            if indexed_n and path not in indexed_n:
                continue
            if path:
                ledger.upsert_change("modify", change_entry(path=path, why="Reasoner-selected MODIFY"))
        elif isinstance(entry, dict):
            path = _norm(str(entry.get("path") or ""))
            if indexed_n and path not in indexed_n:
                continue
            if path:
                ledger.upsert_change(
                    "modify",
                    change_entry(
                        path=path,
                        symbols=list(entry.get("symbols") or []),
                        why=str(entry.get("why") or "Reasoner-selected MODIFY"),
                        change=str(entry.get("change") or ""),
                        evidence=str(entry.get("evidence") or path),
                    ),
                )

    for entry in draft.get("create") or []:
        if isinstance(entry, str):
            path = _norm(entry)
            if indexed_n and path in indexed_n:
                continue
            if path:
                ledger.upsert_change("create", create_entry(path=path, purpose="New module for feature"))
        elif isinstance(entry, dict):
            path = _norm(str(entry.get("path") or ""))
            if path and (not indexed_n or path not in indexed_n):
                ledger.upsert_change(
                    "create",
                    create_entry(
                        path=path,
                        purpose=str(entry.get("purpose") or entry.get("why") or ""),
                        pattern_from=_norm(str(entry.get("pattern_from") or "")),
                        what_goes_here=str(entry.get("what_goes_here") or ""),
                    ),
                )

    for entry in draft.get("wire") or []:
        path = _norm(str(entry.get("path") if isinstance(entry, dict) else entry or ""))
        if indexed_n and path not in indexed_n:
            continue
        if path:
            why = str(entry.get("why") or "Import/wire shared component") if isinstance(entry, dict) else "Import/wire"
            ledger.upsert_change("wire", change_entry(path=path, why=why, change="Add import and usage"))

    for entry in draft.get("read") or []:
        path = _norm(str(entry.get("path") if isinstance(entry, dict) else entry or ""))
        if indexed_n and path not in indexed_n:
            continue
        if path:
            why = str(entry.get("why") or "Analog reference") if isinstance(entry, dict) else "Analog reference"
            ledger.upsert_change("read", read_entry(path=path, why=why))


def _apply_intent(ledger: PlanningLedger, data: dict[str, Any]) -> None:
    intent_raw = data.get("intent")
    if not isinstance(intent_raw, dict):
        return
    intent = ledger.task_ledger.setdefault("intent", {})
    if intent_raw.get("goal"):
        intent["goal"] = str(intent_raw["goal"])
    if intent_raw.get("change_type"):
        intent["change_type"] = str(intent_raw["change_type"])
    if intent_raw.get("non_goals"):
        intent["non_goals"] = [str(x) for x in intent_raw["non_goals"] if x]
    if intent_raw.get("acceptance"):
        intent["acceptance"] = [str(x) for x in intent_raw["acceptance"] if x]


def _prepare_questions(
    raw_questions: list[dict[str, Any]],
    ledger: PlanningLedger,
    batch: int,
    *,
    forbidden: set[str],
    retrieval_blocked: bool,
) -> list[dict[str, Any]]:
    if retrieval_blocked:
        return []
    prepared: list[dict[str, Any]] = []
    for i, q in enumerate(raw_questions[:batch]):
        if not isinstance(q, dict):
            continue
        axis = str(q.get("axis") or "blast_radius")
        if axis in forbidden:
            continue
        opts = [o for o in (q.get("options") or []) if isinstance(o, dict)]
        product = [o for o in opts if str(o.get("id") or "") != REGENERATE_ID]
        if len(product) < 3:
            continue
        for opt in product:
            if not opt.get("implies_paths"):
                opt["implies_paths"] = option_implies_paths(opt)
        opts = recommended_first(ensure_regenerate(product), q.get("recommended"))
        prepared.append(
            {
                "id": str(q.get("id") or f"D{i + 1}"),
                "header": str(q.get("header") or "Decision")[:12],
                "question": str(q.get("question") or "Which approach?"),
                "axis": axis,
                "multi_select": bool(q.get("multi_select")),
                "recommended": str(q.get("recommended") or product[0].get("id") or ""),
                "options": opts,
            }
        )
    validated = validate_questions(prepared, batch=batch, ledger=ledger)
    if validated:
        ledger.task_ledger["pending_questions"] = validated
    return validated


class PlanningReasoner:
    def __init__(
        self,
        *,
        assembler: Any,
        gateway: Any | None = None,
        query_service: Any | None = None,
    ) -> None:
        self._assembler = assembler
        self._gateway = gateway
        self._tools = PlanningToolExecutor(
            assembler=assembler,
            repo=getattr(query_service or getattr(assembler, "_query", None), "_repo", None),
            query_service=query_service or getattr(assembler, "_query", None),
        )

    async def _emit(self, on_status: StatusCallback, state: str) -> None:
        if on_status is not None:
            await on_status(state)

    async def _llm_json(self, prompt: str, *, max_tokens: int = 4096) -> dict[str, Any] | None:
        if self._gateway is None or not hasattr(self._gateway, "complete_planning_json"):
            return None
        try:
            data = await self._gateway.complete_planning_json(prompt, max_tokens=max_tokens)
        except Exception as exc:
            logger.warning("planning.reasoner_llm_failed", error=str(exc))
            return None
        return data if isinstance(data, dict) else None

    def _build_context(self, ledger: PlanningLedger, tool_log: list[dict[str, Any]]) -> str:
        profile = ledger.progress.get("repo_profile") or {}
        brief = ledger.progress.get("planning_brief") or {}
        retrieval_meta = ledger.progress.get("retrieval_meta") or {}
        forbidden = sorted(_forbidden_axes(ledger))
        retrieval_blocked = bool(ledger.progress.get("retrieval_blocked"))
        parts = [
            f"Original request: {ledger.original_request}",
            f"Planning brief: {json.dumps(brief, ensure_ascii=False)[:3000]}",
            f"Forbidden axes (do not ask): {json.dumps(forbidden)}",
            f"Retrieval blocked: {retrieval_blocked}",
            f"Answer log: {json.dumps(ledger.task_ledger.get('answer_log') or [], ensure_ascii=False)[:3000]}",
            f"Winning design: {json.dumps(ledger.task_ledger.get('winning_design') or {}, ensure_ascii=False)[:2000]}",
            f"Repo profile: {json.dumps(profile, ensure_ascii=False)[:1500]}",
            f"Retrieval meta: {json.dumps(retrieval_meta, ensure_ascii=False)[:4000]}",
            f"Tool results: {json.dumps(tool_log, ensure_ascii=False)[:12000]}",
            f"Closed axes: {json.dumps(list(ledger.task_ledger.get('answer_log') or []), ensure_ascii=False)[:1000]}",
        ]
        return "\n".join(parts)

    async def run(
        self,
        ledger: PlanningLedger,
        *,
        user_id: Any,
        project_id: Any,
        indexed: set[str],
        db_session: Any | None = None,
        on_status: StatusCallback = None,
    ) -> ReasonerResult:
        from app.config import settings as cfg

        max_tool_rounds = int(getattr(cfg, "planning_tool_max_rounds", 3) or 3)
        confidence_threshold = float(getattr(cfg, "planning_critic_auto_fact_confidence", 0.85) or 0.85)
        batch = int(getattr(cfg, "planning_question_batch", 3) or 3)
        forbidden = _forbidden_axes(ledger)

        await self._emit(on_status, "understanding")
        profile = ledger.progress.get("repo_profile") or {}
        await build_planning_brief(
            ledger,
            gateway=self._gateway,
            indexed=indexed,
            profile=profile if isinstance(profile, dict) else None,
        )
        ground_request(
            ledger,
            indexed=indexed,
            repo=self._tools._repo,
            project_id=str(project_id),
        )

        await self._emit(on_status, "searching")
        tool_log: list[dict[str, Any]] = []
        inner_round = int(ledger.progress.get("inner_round") or 0)
        cached_search = ledger.progress.get("tool_search")
        if cached_search and inner_round > 1:
            initial = {
                "search_codebase": cached_search,
                "get_symbol_summaries": ledger.progress.get("tool_summaries") or {"summaries": []},
            }
            tool_log.append({"round": 0, "tools": initial, "cached": True})
            assemble_confidence = float(cached_search.get("confidence") or 0.0)
        else:
            initial = await self._tools.run_initial_tools(
                user_id=user_id,
                project_id=project_id,
                ledger=ledger,
                db_session=db_session,
                on_status=on_status,
            )
            tool_log.append({"round": 0, "tools": initial})
            assemble_confidence = float((initial.get("search_codebase") or {}).get("confidence") or 0.0)

        retrieval_blocked = bool(ledger.progress.get("retrieval_blocked"))
        should_deepen = inner_round > 1 and (
            ledger.progress.get("thin_evidence_retry")
            or ledger.progress.get("reflection")
        )
        if should_deepen:
            deepen = await self._tools.deepen_search(
                user_id=user_id,
                project_id=project_id,
                ledger=ledger,
                db_session=db_session,
            )
            if deepen:
                tool_log.append({"round": "deepen", "tools": {"search_codebase": deepen}})
                ledger.progress["tool_search"] = deepen
                assemble_confidence = max(
                    assemble_confidence,
                    float(deepen.get("confidence") or 0.0),
                )
                retrieval_blocked = bool(ledger.progress.get("retrieval_blocked"))

        await self._emit(on_status, "reasoning")
        context = self._build_context(ledger, tool_log)
        data = await self._llm_json(
            REASONER_PROMPT.format(context=context),
            max_tokens=int(getattr(cfg, "planning_reasoner_max_tokens", 4096) or 4096),
        )

        for round_i in range(1, max_tool_rounds):
            if not isinstance(data, dict):
                break
            action = str(data.get("action") or "final")
            if action != "tools":
                break
            calls = data.get("tool_calls") or []
            if not isinstance(calls, list) or not calls:
                break
            round_results: dict[str, Any] = {}
            for call in calls[:6]:
                if not isinstance(call, dict):
                    continue
                name = str(call.get("name") or "")
                args = call.get("args") if isinstance(call.get("args"), dict) else {}
                result = await self._tools.execute_tool_call(
                    name,
                    args,
                    user_id=user_id,
                    project_id=project_id,
                    ledger=ledger,
                    db_session=db_session,
                )
                round_results[name] = result
            tool_log.append({"round": round_i, "tools": round_results})
            context = self._build_context(ledger, tool_log)
            data = await self._llm_json(
                REASONER_TOOL_ROUND_PROMPT.format(context=context, tool_results=json.dumps(round_results)[:6000]),
                max_tokens=int(getattr(cfg, "planning_reasoner_max_tokens", 4096) or 4096),
            )

        if not isinstance(data, dict):
            return await self._fallback_result(ledger, indexed, initial, assemble_confidence)

        apply_semantic_parse(ledger, data)
        _apply_intent(ledger, data)
        for fact in _filter_facts(data.get("facts") or [], indexed):
            ledger.add_fact(fact, source="reasoner")

        confidence = float(data.get("confidence") or 0.0)
        meta = ledger.progress.get("retrieval_meta") or {}
        uncovered = meta.get("uncovered_obligations") or [] if isinstance(meta, dict) else []
        thin = (
            bool(data.get("thin_evidence"))
            or assemble_confidence < 0.25
            or (bool(uncovered) and assemble_confidence < confidence_threshold)
        )

        draft = data.get("change_set_draft")
        if isinstance(draft, dict) and not thin:
            _apply_change_set_draft(ledger, draft, indexed)

        needs_user = bool(data.get("needs_user_input"))
        raw_questions = data.get("questions") if isinstance(data.get("questions"), list) else []

        if (
            needs_user
            and confidence < confidence_threshold
            and raw_questions
            and not retrieval_blocked
            and not uncovered
        ):
            questions = _prepare_questions(
                raw_questions,
                ledger,
                batch,
                forbidden=forbidden,
                retrieval_blocked=retrieval_blocked,
            )
            if questions:
                return ReasonerResult(
                    needs_user_input=True,
                    questions=questions,
                    confidence=confidence,
                    facts=_filter_facts(data.get("facts") or [], indexed),
                    assemble_confidence=assemble_confidence,
                )

        if thin and not (draft and (draft.get("modify") or draft.get("create"))):
            return ReasonerResult(
                thin_evidence=True,
                confidence=confidence,
                assemble_confidence=assemble_confidence,
            )

        return ReasonerResult(
            needs_user_input=False,
            confidence=confidence,
            facts=_filter_facts(data.get("facts") or [], indexed),
            assemble_confidence=assemble_confidence,
        )

    async def _fallback_result(
        self,
        ledger: PlanningLedger,
        indexed: set[str],
        initial: dict[str, Any],
        assemble_confidence: float,
    ) -> ReasonerResult:
        """Gateway-off: seeds-only MODIFY from search hits."""
        symbols = (initial.get("search_codebase") or {}).get("symbols") or []
        modify = []
        for sym in symbols[:5]:
            p = str(sym.get("file_path") or "").replace("\\", "/").strip()
            if p and (not indexed or p in indexed):
                modify.append({"path": p, "why": "Retrieval seed (no reasoner LLM)"})
        if modify:
            _apply_change_set_draft(ledger, {"modify": modify, "create": [], "wire": [], "read": []}, indexed)
            return ReasonerResult(
                confidence=assemble_confidence,
                assemble_confidence=assemble_confidence,
                thin_evidence=assemble_confidence < 0.4,
            )
        return ReasonerResult(thin_evidence=True, assemble_confidence=assemble_confidence)
