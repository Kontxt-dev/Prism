"""Magentic-One dual-loop orchestrator: inner locate/reason/critic, outer questions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator
from uuid import UUID

from app.core.logging import get_logger
from app.planning.analog_paths import indexed_path_set
from app.planning.blast_radius import expand_until_fixed_point
from app.planning.completeness import evaluate_pre_compose_gates
from app.planning.critic import evaluate_async as critic_evaluate
from app.planning.design_diff import design_diff
from app.planning.feature_locator import build_search_query, locate_from_assembled
from app.planning.formatted_prompt import render_formatted_prompt
from app.planning.intent_parser import parse_intent
from app.planning.ledger import PlanningLedger, new_ledger
from app.planning.prompt_critic import critique
from app.planning.question_compiler import REGENERATE_ID, compile_questions
from app.planning.status import (
    STATUS_COMPOSING,
    STATUS_EXPLORING,
    STATUS_QUESTIONING,
    STATUS_READY,
    STATUS_REASONING,
    USER_STATUS_COPY,
)

logger = get_logger(__name__)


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


def _indexed_from_repo(repo: Any, project_id: str) -> set[str]:
    if repo is None or not hasattr(repo, "list_files"):
        return set()
    try:
        return indexed_path_set(repo.list_files(project_id))
    except Exception:
        return set()


def ingest_answers(ledger: PlanningLedger, answers: dict[str, list[str]]) -> list[str]:
    """Apply option ids. Returns question ids that requested regenerate."""
    regen: list[str] = []
    pending = {str(q.get("id")): q for q in ledger.pending_questions()}
    for qid, option_ids in answers.items():
        q = pending.get(str(qid))
        ids = [str(x) for x in (option_ids or [])]
        if REGENERATE_ID in ids:
            regen.append(str(qid))
            if q:
                labels = [
                    str(opt.get("label") or "")
                    for opt in (q.get("options") or [])
                    if str(opt.get("id") or "") != REGENERATE_ID
                ]
                rejected = ledger.task_ledger.setdefault("rejected_option_labels", [])
                for lab in labels:
                    if lab and lab not in rejected:
                        rejected.append(lab)
            ledger.task_ledger.setdefault("answer_log", []).append(
                {
                    "round": ledger.round,
                    "question_id": qid,
                    "option_id": REGENERATE_ID,
                    "implies": "",
                }
            )
            continue
        labels = []
        implies_parts = []
        for oid in ids:
            if not q:
                continue
            for opt in q.get("options") or []:
                if str(opt.get("id") or "") == oid:
                    labels.append(str(opt.get("label") or oid))
                    implies_parts.append(str(opt.get("implies") or ""))
                    break
        claim = f"{qid} = {', '.join(ids)}"
        ledger.add_fact(claim, source="user")
        ledger.task_ledger.setdefault("answer_log", []).append(
            {
                "round": ledger.round,
                "question_id": qid,
                "option_id": ",".join(ids),
                "implies": "; ".join(p for p in implies_parts if p),
            }
        )
        if q and not q.get("multi_select"):
            designs = ledger.task_ledger.setdefault(
                "competing_designs",
                {"A": {"name": "", "summary": "", "files": []}, "B": {"name": "", "summary": "", "files": []}},
            )
            if "design_a" in ids:
                designs["B"] = {
                    "name": "(rejected)",
                    "summary": "User selected Design A",
                    "files": [],
                }
            elif "design_b" in ids:
                designs["A"] = {
                    "name": "(rejected)",
                    "summary": "User selected Design B",
                    "files": [],
                }
            else:
                winner = (labels[0] if labels else ids[0]) if ids else ""
                implies = "; ".join(p for p in implies_parts if p)
                designs["A"] = {
                    "name": winner or "Selected approach",
                    "summary": implies or "User-selected approach",
                    "files": list(designs.get("A", {}).get("files") or []),
                }
                designs["B"] = {
                    "name": "(rejected)",
                    "summary": f"User selected {winner}",
                    "files": [],
                }
    ledger.invalidate_change_set_on_answer()
    if regen:
        ledger.progress["last_deepen_reason"] = "regenerate:" + ",".join(regen)
        ledger.progress["reflection"] = (
            "User rejected the previous option set. Propose different options "
            "for: " + ", ".join(regen)
        )
    return regen


class PlanningOrchestrator:
    def __init__(
        self,
        *,
        assembler: Any,
        query_service: Any | None = None,
        gateway: Any | None = None,
        on_persist: Any | None = None,
    ) -> None:
        self._assembler = assembler
        self._query = query_service or getattr(assembler, "_query", None)
        self._gateway = gateway
        self._on_persist = on_persist

    async def _checkpoint(self, ledger: PlanningLedger) -> None:
        if self._on_persist is None:
            return
        try:
            await self._on_persist(ledger)
        except Exception as exc:
            logger.warning("planning.persist_failed", error=str(exc))

    def _repo(self) -> Any:
        return getattr(self._query, "_repo", None) if self._query is not None else None

    async def run_inner(
        self,
        ledger: PlanningLedger,
        *,
        user_id: UUID,
        project_id: UUID,
        db_session: Any | None = None,
        deepen: bool = False,
    ) -> PlanningTurnResult:
        from app.config import settings as cfg

        inner_round = int(ledger.progress.get("inner_round") or 0) + 1
        ledger.progress["inner_round"] = inner_round
        max_inner = int(getattr(cfg, "planning_inner_max_rounds", 8) or 8)
        if inner_round > max_inner:
            stall = int(ledger.progress.get("stall_count") or 0) + 1
            ledger.progress["stall_count"] = stall
            ledger.progress["reflection"] = (
                "Inner loop stalled. Missing evidence or completeness; replan from facts."
            )
            if stall == 1:
                ledger.progress["inner_round"] = 0
                await self._checkpoint(ledger)
                return await self.run_inner(
                    ledger,
                    user_id=user_id,
                    project_id=project_id,
                    db_session=db_session,
                    deepen=True,
                )
            ledger.task_ledger["allow_abstain_ship"] = True
            ledger.task_ledger["change_set_fixed_point"] = True
            return await self._compose(
                ledger,
                project_id,
                user_id=user_id,
                db_session=db_session,
                critic_retry=True,
            )

        ledger.reset_progress(keep_stall=True, keep_reflection=True)
        ledger.progress["inner_round"] = inner_round
        ledger.status = STATUS_EXPLORING
        await self._checkpoint(ledger)

        repo = self._repo()
        pid = str(project_id)
        indexed = _indexed_from_repo(repo, pid)
        query = build_search_query(ledger)
        assembled = None
        if self._assembler is not None:
            try:
                assembled = await self._assembler.assemble(
                    user_id=user_id,
                    project_id=project_id,
                    query=query or ledger.original_request,
                    db_session=db_session,
                )
            except Exception as exc:
                logger.warning("planning.assemble_failed", error=str(exc))
                assembled = {"symbols": []}
        else:
            assembled = {"symbols": []}

        confidence = float(getattr(assembled, "confidence", 0.0) or 0.0)
        seeds = locate_from_assembled(
            ledger,
            assembled,
            files=repo.list_files(pid) if repo is not None and hasattr(repo, "list_files") else [],
            deepen=deepen or bool(ledger.progress.get("last_deepen_reason")),
        )
        if not indexed and seeds:
            indexed = {
                str(h.get("file_path") or h.get("path") or "").replace("\\", "/")
                for h in seeds
                if h.get("file_path") or h.get("path")
            }

        ledger.status = STATUS_REASONING
        await parse_intent(
            ledger,
            seeds,
            gateway=self._gateway,
            indexed_files=indexed,
        )
        design_diff(ledger)

        if repo is not None:
            expand_until_fixed_point(
                ledger,
                project_id=pid,
                repo=repo,
                seed_hits=seeds,
                indexed_files=indexed,
            )
        else:
            # No graph: still mark seeds as modify and auditor from those paths
            from app.planning.blast_radius import audit_layers
            from app.planning.ledger import change_entry

            for h in seeds:
                path = str(h.get("file_path") or h.get("path") or "").replace("\\", "/")
                if path:
                    start = h.get("start_line") or 1
                    end = h.get("end_line") or start
                    ledger.upsert_change(
                        "modify",
                        change_entry(
                            path=path,
                            why="Seed file (no graph available)",
                            change="Adapt for the feature",
                            evidence=f"{path}:{start}-{end}",
                        ),
                    )
            audit_layers(ledger, indexed=indexed, seed_paths=[str(h.get("file_path") or "") for h in seeds])
            ledger.task_ledger["change_set_fixed_point"] = True
        await self._checkpoint(ledger)

        verdict = await critic_evaluate(
            ledger,
            auto_fact_confidence=float(getattr(cfg, "planning_critic_auto_fact_confidence", 0.85) or 0.85),
            assemble_confidence=confidence,
            gateway=self._gateway,
        )
        await self._checkpoint(ledger)
        thin = bool(verdict.get("thin_evidence"))
        if thin and inner_round < max_inner:
            ledger.progress["last_deepen_reason"] = ledger.progress.get("last_deepen_reason") or "thin_evidence"
            ledger.progress["reflection"] = "Evidence too thin to ask. Deepen retrieval and re-locate."
            return await self.run_inner(
                ledger,
                user_id=user_id,
                project_id=project_id,
                db_session=db_session,
                deepen=True,
            )

        if verdict.get("ask") and ledger.task_ledger.get("open_decisions"):
            outer_max = int(getattr(cfg, "planning_outer_max_question_rounds", 8) or 8)
            if ledger.round >= outer_max:
                ledger.task_ledger["allow_abstain_ship"] = True
                return await self._compose(
                    ledger,
                    project_id,
                    user_id=user_id,
                    db_session=db_session,
                    critic_retry=True,
                )
            batch = int(getattr(cfg, "planning_question_batch", 3) or 3)
            questions = await compile_questions(ledger, gateway=self._gateway, batch=batch)
            ledger.status = STATUS_QUESTIONING
            await self._checkpoint(ledger)
            return PlanningTurnResult(
                ledger=ledger,
                questions=questions,
                inferences=ledger.shown_inferences(),
                thin_evidence=False,
            )

        ok, failures = evaluate_pre_compose_gates(
            ledger,
            indexed_files=indexed,
            min_confidence=float(getattr(cfg, "planning_critic_auto_fact_confidence", 0.85) or 0.85),
        )
        if not ok and inner_round < max_inner:
            ledger.progress["reflection"] = "Completeness gates failed: " + "; ".join(failures[:8])
            if ledger.task_ledger.get("open_decisions"):
                questions = await compile_questions(
                    ledger,
                    gateway=self._gateway,
                    batch=int(getattr(cfg, "planning_question_batch", 3) or 3),
                )
                ledger.status = STATUS_QUESTIONING
                await self._checkpoint(ledger)
                return PlanningTurnResult(
                    ledger=ledger,
                    questions=questions,
                    inferences=ledger.shown_inferences(),
                )
            return await self.run_inner(
                ledger,
                user_id=user_id,
                project_id=project_id,
                db_session=db_session,
                deepen=True,
            )
        if not ok:
            ledger.task_ledger["allow_abstain_ship"] = True
            ledger.progress["reflection"] = "Completeness gates failed after stall: " + "; ".join(failures[:8])

        return await self._compose(
            ledger,
            project_id,
            user_id=user_id,
            db_session=db_session,
            critic_retry=not ok,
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
                "content": composer_context(ledger) + "\n\nRequired skeleton (do not drop sections):\n" + skeleton[:100000],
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
        if not text:
            return None
        if any(f"## {section}" not in text for section in REQUIRED_SECTIONS):
            return None
        return text

    async def _compose(
        self,
        ledger: PlanningLedger,
        project_id: UUID,
        *,
        user_id: UUID | None = None,
        db_session: Any | None = None,
        critic_retry: bool = False,
    ) -> PlanningTurnResult:
        from app.planning.prompt_critic import critique_async

        ledger.status = STATUS_COMPOSING
        await self._checkpoint(ledger)
        repo = self._repo()
        indexed = _indexed_from_repo(repo, str(project_id))
        allow = bool(ledger.task_ledger.get("allow_abstain_ship"))
        skeleton = render_formatted_prompt(ledger, allow_abstain=allow)
        text = await self._llm_compose(ledger, skeleton)
        if not text:
            text = skeleton
        ok, errors = await critique_async(
            text, ledger, indexed_files=indexed, allow_abstain=allow, gateway=self._gateway
        )
        if not ok:
            ledger.progress["reflection"] = "Prompt critic failed: " + "; ".join(errors[:8])
            logger.warning("planning.prompt_critic_failed", errors=errors[:8])
            if not allow and not critic_retry and user_id is not None:
                return await self.run_inner(
                    ledger,
                    user_id=user_id,
                    project_id=project_id,
                    db_session=db_session,
                    deepen=True,
                )
            # Never stream a critic-failing body. Deterministic contract + stall ABSTAIN only.
            ledger.task_ledger["allow_abstain_ship"] = True
            text = render_formatted_prompt(ledger, allow_abstain=True)
            ok, errors = critique(text, ledger, indexed_files=indexed, allow_abstain=True)
        ledger.status = STATUS_READY
        await self._checkpoint(ledger)
        return PlanningTurnResult(
            ledger=ledger,
            inferences=ledger.shown_inferences(),
            formatted_prompt=text,
            prompt_critic_ok=ok,
            gate_failures=errors if not ok else [],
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
        return await self.run_inner(state, user_id=user_id, project_id=project_id, db_session=db_session)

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
        await self._checkpoint(ledger)
        return await self.run_inner(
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
    yield stream_status(ledger.status if ledger.status != STATUS_READY else STATUS_COMPOSING)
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
        yield {
            "type": "data-questions",
            "data": {"round": ledger.round, "questions": result.questions},
        }
        yield {"type": "finish"}
        return
    text = result.formatted_prompt or ""
    yield stream_status(STATUS_COMPOSING)
    yield {"type": "start-step"}
    yield {"type": "text-start", "id": message_id}
    # Stream in chunks so the UI can paint without waiting for the full contract
    chunk = 400
    for i in range(0, len(text), chunk):
        yield {"type": "text-delta", "id": message_id, "delta": text[i : i + chunk]}
    yield {"type": "text-end", "id": message_id}
    yield {"type": "finish-step"}
    yield {"type": "finish"}
