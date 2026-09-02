"""Planning orchestrator — LLM reasoner + outer Q&A loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable
from uuid import UUID

from app.core.logging import get_logger
from app.planning.analog_paths import indexed_path_set
from app.planning.blast_radius import expand_once
from app.planning.completeness import evaluate_pre_compose_gates
from app.planning.formatted_prompt import render_formatted_prompt
from app.planning.ledger import PlanningLedger, new_ledger
from app.planning.normalize_change_set import normalize_change_set
from app.planning.planning_reasoner import PlanningReasoner
from app.planning.planning_tools import clear_stale_retrieval_if_needed
from app.planning.planning_verify import run_verify, verify_contract_citations
from app.planning.prompt_critic import critique_async
from app.planning.question_compiler import REGENERATE_ID, option_implies_paths, paths_from_implies
from app.planning.semantic_parse import get_semantic_parse
from app.planning.status import (
    STATUS_CLOSING,
    STATUS_COMPOSING,
    STATUS_EXPLORING,
    STATUS_FAILED,
    STATUS_QUESTIONING,
    STATUS_READY,
    STATUS_REASONING,
    STATUS_SEARCHING,
    STATUS_UNDERSTANDING,
    STATUS_VERIFYING,
    USER_STATUS_COPY,
)

logger = get_logger(__name__)

StatusCallback = Callable[[str], Awaitable[None]] | None


@dataclass
class PlanningTurnResult:
    ledger: PlanningLedger
    questions: list[dict[str, Any]] = field(default_factory=list)
    inferences: list[dict[str, Any]] = field(default_factory=list)
    formatted_prompt: str | None = None
    prompt_critic_ok: bool = False
    thin_evidence: bool = False
    gate_failures: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        return self.ledger.status


def _log_planning_turn(ledger: PlanningLedger, *, extra: dict[str, Any] | None = None) -> None:
    cs = ledger.task_ledger.get("change_set") or {}
    payload = {
        "modify": [e.get("path") for e in (cs.get("modify") or [])],
        "create": [e.get("path") for e in (cs.get("create") or [])],
        "round": ledger.round,
        "inner_round": ledger.progress.get("inner_round"),
        "semantic_parse": ledger.progress.get("semantic_parse"),
    }
    if extra:
        payload.update(extra)
    logger.info("planning.turn", **payload)


def _indexed_from_repo(repo: Any, project_id: str) -> set[str]:
    if repo is None or not hasattr(repo, "list_files"):
        return set()
    try:
        return indexed_path_set(repo.list_files(project_id))
    except Exception:
        return set()


def _union_paths(*groups: list[str] | set[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group or []:
            n = str(raw).replace("\\", "/").strip()
            if n and n not in seen:
                seen.add(n)
                out.append(n)
    return out


def ingest_answers(ledger: PlanningLedger, answers: dict[str, list[str]]) -> list[str]:
    """Apply option ids. Returns question ids that requested regenerate."""
    pending = {str(q.get("id")): q for q in ledger.pending_questions()}
    product_pick = False
    indexed = {str(p).replace("\\", "/") for p in (ledger.progress.get("indexed_paths") or []) if p}
    regen: list[str] = []

    for qid, option_ids in answers.items():
        q = pending.get(str(qid))
        ids = [str(x) for x in (option_ids or [])]
        axis = str(q.get("axis") or "") if q else ""

        if REGENERATE_ID in ids:
            regen.append(str(qid))
            if q:
                for opt in q.get("options") or []:
                    lab = str(opt.get("label") or "")
                    if lab and str(opt.get("id") or "") != REGENERATE_ID:
                        rejected = ledger.task_ledger.setdefault("rejected_option_labels", [])
                        if lab not in rejected:
                            rejected.append(lab)
            ledger.task_ledger.setdefault("answer_log", []).append(
                {"round": ledger.round, "question_id": qid, "option_id": REGENERATE_ID, "implies": "", "axis": axis}
            )
            continue

        labels: list[str] = []
        implies_parts: list[str] = []
        implied_files: list[str] = []
        pattern = "unknown"
        create_paths: list[str] = []

        for oid in ids:
            if not q:
                continue
            for opt in q.get("options") or []:
                if str(opt.get("id") or "") == oid:
                    labels.append(str(opt.get("label") or oid))
                    implies_parts.append(str(opt.get("implies") or opt.get("description") or ""))
                    implied_files.extend(option_implies_paths(opt, indexed=indexed or None))
                    pattern = str(opt.get("pattern") or pattern)
                    for cp in opt.get("implies_create_paths") or []:
                        n = str(cp).replace("\\", "/").strip()
                        if n:
                            create_paths.append(n)
                    break

        implies = "; ".join(p for p in implies_parts if p)
        if not implied_files:
            implied_files = paths_from_implies(implies, indexed=indexed or None)

        ledger.add_fact(f"{qid} = {', '.join(ids)}", source="user")
        ledger.task_ledger.setdefault("answer_log", []).append(
            {
                "round": ledger.round,
                "question_id": qid,
                "option_id": ",".join(ids),
                "implies": implies,
                "axis": axis,
                "pattern": pattern,
            }
        )

        if q and not q.get("multi_select"):
            product_pick = True
            prior_winner = list((ledger.task_ledger.get("winning_design") or {}).get("files") or [])
            sp = get_semantic_parse(ledger)
            impl_seeds = list(ledger.progress.get("impl_seeds") or [])
            surface = list(sp.decision_pattern.surface_files)
            if pattern == "centralized_create" or sp.decision_pattern.kind == "centralized_create":
                files = _union_paths(prior_winner, implied_files, create_paths, impl_seeds)
            elif pattern == "per_file":
                files = _union_paths(prior_winner, implied_files, surface)
            else:
                files = _union_paths(prior_winner, implied_files, impl_seeds)

            winner_name = labels[0] if labels else ids[0] if ids else "Selected approach"
            ledger.task_ledger["competing_designs"] = {
                "A": {"name": winner_name, "summary": implies or "User-selected approach", "files": files},
                "B": {"name": "(rejected)", "summary": f"User selected {winner_name}", "files": []},
            }
            ledger.task_ledger["winning_design"] = {
                "name": winner_name,
                "summary": implies or "User-selected approach",
                "files": files,
                "implies": implies,
                "option_id": ",".join(ids),
                "axis": axis,
                "pattern": pattern,
            }
            if pattern == "centralized_create":
                sp = ledger.progress.setdefault("semantic_parse", {})
                if isinstance(sp, dict):
                    sp["decision_pattern"] = {
                        "kind": "centralized_create",
                        "impl_files": files[:5],
                        "surface_files": surface,
                        "create_paths": create_paths,
                        "wire_only_surfaces": True,
                    }

    ledger.invalidate_change_set_on_answer()
    ledger.task_ledger["pending_questions"] = []
    if regen and not product_pick:
        ledger.task_ledger["winning_design"] = None
    if regen:
        ledger.progress["reflection"] = "User rejected options for: " + ", ".join(regen)
    return regen


class PlanningOrchestrator:
    def __init__(
        self,
        *,
        assembler: Any,
        query_service: Any | None = None,
        gateway: Any | None = None,
        on_persist: Any | None = None,
        on_status: StatusCallback = None,
    ) -> None:
        self._assembler = assembler
        self._query = query_service or getattr(assembler, "_query", None)
        self._gateway = gateway
        self._on_persist = on_persist
        self._on_status = on_status
        self._reasoner = PlanningReasoner(
            assembler=assembler,
            gateway=gateway,
            query_service=self._query,
        )

    async def _checkpoint(self, ledger: PlanningLedger) -> None:
        if self._on_persist is None:
            return
        try:
            await self._on_persist(ledger)
        except Exception as exc:
            logger.warning("planning.persist_failed", error=str(exc))

    async def _emit_status(self, ledger: PlanningLedger, internal: str) -> None:
        ledger.status = internal  # type: ignore[assignment]
        if self._on_status is not None:
            copy = USER_STATUS_COPY.get(internal, internal)
            await self._on_status(copy)

    def _repo(self) -> Any:
        return getattr(self._query, "_repo", None) if self._query is not None else None

    async def run_turn(
        self,
        ledger: PlanningLedger,
        *,
        user_id: UUID,
        project_id: UUID,
        db_session: Any | None = None,
    ) -> PlanningTurnResult:
        from app.config import settings as cfg

        inner_round = int(ledger.progress.get("inner_round") or 0) + 1
        ledger.progress["inner_round"] = inner_round
        max_inner = int(getattr(cfg, "planning_inner_max_rounds", 2) or 2)

        repo = self._repo()
        pid = str(project_id)
        indexed = _indexed_from_repo(repo, pid)
        ledger.progress["indexed_paths"] = sorted(indexed)
        clear_stale_retrieval_if_needed(ledger, project_id, repo)

        from app.planning.repo_profile import attach_repo_profile

        ledger.status = STATUS_EXPLORING
        await self._emit_status(ledger, STATUS_EXPLORING)
        attach_repo_profile(ledger, project_id=pid, indexed=indexed, repo=repo)

        async def tool_status(state: str) -> None:
            if state == "summarizing":
                if self._on_status is not None:
                    await self._on_status("indexing file summaries")
                ledger.status = STATUS_SEARCHING  # type: ignore[assignment]
                return
            mapping = {
                "understanding": STATUS_UNDERSTANDING,
                "searching": STATUS_SEARCHING,
                "reasoning": STATUS_REASONING,
            }
            await self._emit_status(ledger, mapping.get(state, STATUS_REASONING))

        reason_result = await self._reasoner.run(
            ledger,
            user_id=user_id,
            project_id=project_id,
            indexed=indexed,
            db_session=db_session,
            on_status=tool_status,
        )

        if reason_result.needs_user_input and reason_result.questions:
            outer_max = int(getattr(cfg, "planning_outer_max_question_rounds", 8) or 8)
            if ledger.round >= outer_max:
                ledger.status = STATUS_FAILED
                ledger.progress["gate_failures"] = ["question round limit exceeded"]
                await self._checkpoint(ledger)
                return PlanningTurnResult(
                    ledger=ledger,
                    inferences=ledger.shown_inferences(),
                    gate_failures=["question round limit exceeded"],
                )
            ledger.task_ledger["pending_questions"] = reason_result.questions
            ledger.status = STATUS_QUESTIONING
            await self._emit_status(ledger, STATUS_QUESTIONING)
            await self._checkpoint(ledger)
            return PlanningTurnResult(
                ledger=ledger,
                questions=reason_result.questions,
                inferences=ledger.shown_inferences(),
            )

        if reason_result.thin_evidence and inner_round < max_inner:
            ledger.progress["reflection"] = "Thin evidence — deepen search"
            ledger.progress["thin_evidence_retry"] = True
            return await self.run_turn(
                ledger,
                user_id=user_id,
                project_id=project_id,
                db_session=db_session,
            )

        confidence_threshold = float(getattr(cfg, "planning_critic_auto_fact_confidence", 0.85) or 0.85)
        compose_only = bool(getattr(cfg, "planning_compose_only_on_confident", True))
        if (
            compose_only
            and not reason_result.needs_user_input
            and reason_result.confidence < confidence_threshold
            and inner_round < max_inner
        ):
            ledger.progress["reflection"] = "Low confidence — deepen search"
            ledger.progress.pop("thin_evidence_retry", None)
            return await self.run_turn(
                ledger,
                user_id=user_id,
                project_id=project_id,
                db_session=db_session,
            )

        seeds = ledger.progress.get("seeds") or ledger.progress.get("skeletons") or []
        if repo is not None and seeds:
            await self._emit_status(ledger, STATUS_CLOSING)
            expand_once(
                ledger,
                project_id=pid,
                repo=repo,
                seed_hits=seeds,
                indexed_files=indexed,
            )

        normalize_change_set(ledger, indexed, repo=repo, project_id=pid)
        ledger.task_ledger["change_set_fixed_point"] = True

        await self._emit_status(ledger, STATUS_VERIFYING)
        run_verify(ledger, indexed, repo=repo, project_id=pid)
        normalize_change_set(ledger, indexed, repo=repo, project_id=pid)
        await self._checkpoint(ledger)
        _log_planning_turn(ledger, extra={"phase": "verified"})

        ok, failures = evaluate_pre_compose_gates(
            ledger,
            indexed_files=indexed,
            min_confidence=float(getattr(cfg, "planning_critic_auto_fact_confidence", 0.85) or 0.85),
        )
        ledger.progress["gate_failures"] = list(failures)

        if not ok and inner_round < max_inner:
            ledger.progress["reflection"] = "Gates failed: " + "; ".join(failures[:6])
            ledger.progress.pop("thin_evidence_retry", None)
            return await self.run_turn(
                ledger,
                user_id=user_id,
                project_id=project_id,
                db_session=db_session,
            )

        fail_closed = bool(getattr(cfg, "planning_fail_closed", True))
        if not ok and fail_closed:
            ledger.status = STATUS_FAILED
            await self._checkpoint(ledger)
            return PlanningTurnResult(
                ledger=ledger,
                inferences=ledger.shown_inferences(),
                gate_failures=list(failures),
            )

        return await self._compose(
            ledger,
            project_id,
            user_id=user_id,
            db_session=db_session,
        )

    async def _llm_compose(self, ledger: PlanningLedger, skeleton: str) -> str | None:
        gw = self._gateway
        if gw is None or not hasattr(gw, "stream_chat"):
            return None
        if hasattr(gw, "is_configured") and not gw.is_configured():
            return None
        from app.config import settings as cfg
        from app.planning.formatted_prompt import REQUIRED_SECTIONS, composer_context
        from app.planning.gateway_prompts import COMPOSER_SYSTEM

        messages = [
            {"role": "system", "content": COMPOSER_SYSTEM},
            {
                "role": "user",
                "content": composer_context(ledger) + "\n\nRequired skeleton:\n" + skeleton[:100000],
            },
        ]
        parts: list[str] = []
        try:
            async for delta in gw.stream_chat(
                messages,
                max_tokens=int(getattr(cfg, "planning_composer_max_tokens", 16384) or 16384),
            ):
                parts.append(delta)
        except Exception as exc:
            logger.warning("planning.composer_llm_failed", error=str(exc))
            return None
        text = "".join(parts).strip()
        if not text or any(f"## {section}" not in text for section in REQUIRED_SECTIONS):
            return None
        return text

    async def _compose(
        self,
        ledger: PlanningLedger,
        project_id: UUID,
        *,
        user_id: UUID | None = None,
        db_session: Any | None = None,
    ) -> PlanningTurnResult:
        from app.config import settings as cfg

        ledger.status = STATUS_COMPOSING
        await self._emit_status(ledger, STATUS_COMPOSING)
        await self._checkpoint(ledger)

        repo = self._repo()
        indexed = _indexed_from_repo(repo, str(project_id))
        if not indexed:
            indexed = {str(p).replace("\\", "/") for p in (ledger.progress.get("indexed_paths") or []) if p}

        normalize_change_set(ledger, indexed, repo=repo, project_id=str(project_id))
        fail_closed = bool(getattr(cfg, "planning_fail_closed", True))
        allow = bool(ledger.task_ledger.get("allow_abstain_ship")) and not fail_closed
        skeleton = render_formatted_prompt(ledger, allow_abstain=allow)
        text = await self._llm_compose(ledger, skeleton) or skeleton

        if bool(getattr(cfg, "planning_verify_citations", True)):
            cite_errors = verify_contract_citations(text, indexed)
            if cite_errors and fail_closed:
                ledger.status = STATUS_FAILED
                ledger.task_ledger["prompt_critic_passed"] = False
                ledger.progress["gate_failures"] = list(cite_errors[:16])
                await self._checkpoint(ledger)
                return PlanningTurnResult(
                    ledger=ledger,
                    inferences=ledger.shown_inferences(),
                    formatted_prompt=None,
                    prompt_critic_ok=False,
                    gate_failures=list(cite_errors),
                )

        ok, errors = await critique_async(
            text, ledger, indexed_files=indexed, allow_abstain=allow, gateway=self._gateway
        )
        if not ok:
            ledger.status = STATUS_FAILED
            ledger.task_ledger["prompt_critic_passed"] = False
            ledger.progress["gate_failures"] = list(errors[:16])
            await self._checkpoint(ledger)
            return PlanningTurnResult(
                ledger=ledger,
                inferences=ledger.shown_inferences(),
                formatted_prompt=None,
                prompt_critic_ok=False,
                gate_failures=list(errors),
            )

        ledger.status = STATUS_READY
        ledger.task_ledger["prompt_critic_passed"] = ok
        await self._checkpoint(ledger)
        return PlanningTurnResult(
            ledger=ledger,
            inferences=ledger.shown_inferences(),
            formatted_prompt=text,
            prompt_critic_ok=ok,
            gate_failures=[],
        )

    async def run_from_draft(
        self,
        *,
        user_id: UUID,
        project_id: UUID,
        draft: str,
        db_session: Any | None = None,
        ledger: PlanningLedger | None = None,
    ) -> PlanningTurnResult:
        state = ledger or new_ledger(draft)
        if not state.original_request:
            state.original_request = draft
        state.progress["inner_round"] = 0
        return await self.run_turn(state, user_id=user_id, project_id=project_id, db_session=db_session)

    async def run_from_answers(
        self,
        ledger: PlanningLedger,
        answers: dict[str, list[str]],
        *,
        user_id: UUID,
        project_id: UUID,
        db_session: Any | None = None,
    ) -> PlanningTurnResult:
        ingest_answers(ledger, answers)
        ledger.round += 1
        ledger.progress["inner_round"] = 0
        await self._checkpoint(ledger)
        return await self.run_turn(
            ledger,
            user_id=user_id,
            project_id=project_id,
            db_session=db_session,
        )


def stream_status(state: str) -> dict[str, Any]:
    copy = USER_STATUS_COPY.get(state, state)
    return {"type": "data-status", "data": {"state": copy}, "transient": True}


async def iter_turn_events(
    result: PlanningTurnResult,
    *,
    message_id: str,
) -> AsyncIterator[dict[str, Any]]:
    ledger = result.ledger
    yield stream_status(ledger.status)
    yield {
        "type": "data-planning",
        "data": {
            "status": ledger.status,
            "round": ledger.round,
            "change_set_counts": ledger.change_set_counts(),
        },
    }
    if result.inferences:
        yield {"type": "data-inferences", "data": {"inferences": result.inferences}}
    if ledger.status == STATUS_QUESTIONING:
        yield {"type": "data-questions", "data": {"round": ledger.round, "questions": result.questions}}
        yield {"type": "finish"}
        return
    if ledger.status == STATUS_FAILED:
        yield {
            "type": "error",
            "errorText": "; ".join(result.gate_failures[:3]) or "Planning failed.",
        }
        yield {"type": "finish"}
        return
    text = result.formatted_prompt or ""
    yield {"type": "start-step"}
    yield {"type": "text-start", "id": message_id}
    chunk = 400
    for i in range(0, len(text), chunk):
        yield {"type": "text-delta", "id": message_id, "delta": text[i : i + chunk]}
    yield {"type": "text-end", "id": message_id}
    yield {"type": "finish-step"}
    yield {"type": "finish"}
