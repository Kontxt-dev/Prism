"""Inner/outer loop: questions, reasoner, regenerate, thin-evidence."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.context.assembler import AssembledContext
from app.planning.feature_locator import build_search_query, locate_from_assembled, repo_tree
from app.planning.ledger import change_entry, new_ledger
from app.planning.planning_loop import (
    PlanningOrchestrator,
    ingest_answers,
    iter_turn_events,
)
from app.planning.planning_reasoner import ReasonerResult
from app.planning.question_compiler import REGENERATE_ID, ensure_regenerate, recommended_first
from app.planning.status import STATUS_QUESTIONING, STATUS_READY


class FakeQuery:
    def __init__(self, repo=None) -> None:
        self._repo = repo


class FakeAssembler:
    def __init__(self, symbols: list[dict], repo=None) -> None:
        self._query = FakeQuery(repo)
        self.symbols = symbols
        self.queries: list[str] = []

    async def assemble(self, **kwargs):
        self.queries.append(str(kwargs.get("query") or ""))
        return AssembledContext(
            query=str(kwargs.get("query") or ""),
            query_class="code",
            symbols=self.symbols,
            pack={},
            confidence=0.9,
        )


def _seed_hits() -> list[dict]:
    return [
        {
            "symbol_id": "q1",
            "file_path": "backend/app/index/enrichment_queue.py",
            "name": "_run_chunk_contexts_step",
            "qualified_name": "enrichment_queue._run_chunk_contexts_step",
            "kind": "function",
            "start_line": 10,
            "end_line": 40,
        },
        {
            "symbol_id": "w1",
            "file_path": "backend/app/index/worker.py",
            "name": "process_job",
            "qualified_name": "worker.process_job",
            "kind": "function",
            "start_line": 1,
            "end_line": 20,
        },
    ]


def _sample_questions() -> list[dict]:
    opts = recommended_first(
        ensure_regenerate(
            [
                {"id": "queue", "label": "Queue-level retry", "description": "Retry in queue", "implies_paths": ["backend/app/index/enrichment_queue.py"]},
                {"id": "worker", "label": "Worker retry", "description": "Retry in worker", "implies_paths": ["backend/app/index/worker.py"]},
                {"id": "gateway", "label": "Gateway retry", "description": "Retry at gateway", "implies_paths": ["backend/app/index/worker.py"]},
            ]
        ),
        "queue",
    )
    return [
        {
            "id": "D1",
            "header": "Retry",
            "question": "Where should retry logic live?",
            "axis": "state_owner",
            "recommended": "queue",
            "options": opts,
        }
    ]


@pytest.mark.asyncio
async def test_draft_emits_questions_not_canvas(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 2)

    async def mock_run(self, ledger, **kwargs):
        return ReasonerResult(
            needs_user_input=True,
            questions=_sample_questions(),
            confidence=0.5,
            assemble_confidence=0.9,
        )

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    orch = PlanningOrchestrator(assembler=FakeAssembler(_seed_hits()), gateway=None)
    result = await orch.run_from_draft(
        user_id=uuid4(),
        project_id=uuid4(),
        draft="add retry for failed enrichments",
    )
    assert result.ledger.status == STATUS_QUESTIONING
    assert result.questions
    assert result.formatted_prompt is None
    events = []
    async for part in iter_turn_events(result, message_id="msg1"):
        events.append(part)
    types = [e.get("type") for e in events]
    assert "data-questions" in types
    assert "text-delta" not in types


@pytest.mark.asyncio
async def test_answer_resets_progress_and_relocates(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 2)
    calls = {"n": 0}

    async def mock_run(self, ledger, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return ReasonerResult(
                needs_user_input=True,
                questions=_sample_questions(),
                confidence=0.5,
                assemble_confidence=0.9,
            )
        return ReasonerResult(confidence=0.9, assemble_confidence=0.9)

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    assembler = FakeAssembler(_seed_hits())
    orch = PlanningOrchestrator(assembler=assembler, gateway=None)
    uid, pid = uuid4(), uuid4()
    first = await orch.run_from_draft(user_id=uid, project_id=pid, draft="add retry for failed enrichments")
    assert first.questions
    qid = first.questions[0]["id"]
    product = next(o["id"] for o in first.questions[0]["options"] if o["id"] != REGENERATE_ID)
    second = await orch.run_from_answers(first.ledger, {qid: [product]}, user_id=uid, project_id=pid)
    assert second.ledger.round >= 1
    assert calls["n"] >= 2


@pytest.mark.asyncio
async def test_thin_evidence_loops_without_questions(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 2)

    async def mock_run(self, ledger, **kwargs):
        return ReasonerResult(thin_evidence=True, assemble_confidence=0.1)

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    orch = PlanningOrchestrator(assembler=FakeAssembler(_seed_hits()), gateway=None)
    result = await orch.run_from_draft(
        user_id=uuid4(),
        project_id=uuid4(),
        draft="add retry for failed enrichments",
    )
    assert result.questions == []
    assert result.ledger.status == STATUS_READY


def test_ingest_regenerate_resets_progress_keeps_facts():
    ledger = new_ledger("add retry")
    ledger.add_fact("index fact", evidence_paths=["a.py"])
    ledger.upsert_change("modify", change_entry(path="a.py"))
    ledger.task_ledger["pending_questions"] = [
        {
            "id": "D1",
            "options": [
                {"id": "queue", "label": "Queue", "implies": "MODIFY q.py"},
                {"id": REGENERATE_ID, "label": "None", "implies": ""},
            ],
        }
    ]
    ledger.progress["seeds"] = [{"path": "a.py"}]
    ingest_answers(ledger, {"D1": [REGENERATE_ID]})
    assert ledger.round == 1
    assert ledger.change_set_paths() == set()
    assert ledger.progress["seeds"] == []
    assert any(f["claim"] == "index fact" for f in ledger.task_ledger["facts"])
    assert "User rejected" in ledger.progress["reflection"]


def test_locate_stratified_tree_seeds_skeletons():
    ledger = new_ledger("add retry")
    assembled = SimpleNamespace(symbols=_seed_hits())
    files = [
        {"path": "backend/app/index/enrichment_queue.py"},
        {"path": "backend/app/index/worker.py"},
        {"path": "frontend/components/chat/chat-panel.tsx"},
    ]
    seeds = locate_from_assembled(ledger, assembled, files=files, deepen=True)
    assert len(seeds) == 2
    assert ledger.progress["locate_step"] == "callers"
    assert ledger.progress["skeletons"]
    assert repo_tree(files)
    q = build_search_query(ledger)
    assert "add retry" in q


def test_ingest_kills_losing_competing_design():
    ledger = new_ledger("add retry")
    ledger.task_ledger["competing_designs"] = {
        "A": {"name": "queue-level retry", "summary": "q", "files": ["q.py"]},
        "B": {"name": "gateway-level retry", "summary": "g", "files": ["g.py"]},
    }
    ledger.task_ledger["pending_questions"] = [
        {
            "id": "D1",
            "axis": "state_owner",
            "multi_select": False,
            "options": [
                {"id": "queue", "label": "Queue-level retry", "implies": "MODIFY q.py"},
                {"id": "gateway", "label": "Gateway", "implies": "MODIFY g.py"},
            ],
        }
    ]
    ingest_answers(ledger, {"D1": ["queue"]})
    assert ledger.task_ledger["competing_designs"]["B"]["name"] == "(rejected)"
    assert ledger.has_winning_design()
    assert ledger.task_ledger["answer_log"][0].get("axis") == "state_owner"


@pytest.mark.asyncio
async def test_persist_callback_on_questioning(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 2)
    saved: list[str] = []

    async def persist(led):
        saved.append(led.status)

    async def mock_run(self, ledger, **kwargs):
        return ReasonerResult(
            needs_user_input=True,
            questions=_sample_questions(),
            confidence=0.5,
            assemble_confidence=0.9,
        )

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    orch = PlanningOrchestrator(
        assembler=FakeAssembler(_seed_hits()),
        gateway=None,
        on_persist=persist,
    )
    result = await orch.run_from_draft(
        user_id=uuid4(),
        project_id=uuid4(),
        draft="add retry for failed enrichments",
    )
    assert result.ledger.status == STATUS_QUESTIONING
    assert "questioning" in saved


@pytest.mark.asyncio
async def test_prompt_critic_fail_returns_failed(monkeypatch):
    monkeypatch.setattr("app.config.settings.planning_inner_max_rounds", 1)

    async def mock_run(self, ledger, **kwargs):
        from app.planning.planning_reasoner import _apply_change_set_draft

        _apply_change_set_draft(
            ledger,
            {"modify": [{"path": "backend/app/index/worker.py"}]},
            {"backend/app/index/worker.py"},
        )
        return ReasonerResult(confidence=0.9, assemble_confidence=0.9)

    async def fail_critique(text, ledger, *, indexed_files, allow_abstain=False, gateway=None):
        return False, ["forced critic fail"]

    monkeypatch.setattr("app.planning.planning_reasoner.PlanningReasoner.run", mock_run)
    monkeypatch.setattr(
        "app.planning.planning_loop.evaluate_pre_compose_gates",
        lambda *a, **k: (True, []),
    )
    monkeypatch.setattr("app.planning.planning_loop.critique_async", fail_critique)

    orch = PlanningOrchestrator(assembler=FakeAssembler(_seed_hits()), gateway=None)
    result = await orch.run_from_draft(
        user_id=uuid4(),
        project_id=uuid4(),
        draft="add retry for failed enrichments",
    )
    from app.planning.status import STATUS_FAILED

    assert result.ledger.status == STATUS_FAILED
    assert result.formatted_prompt is None


def test_ingest_unions_winner_files():
    ledger = new_ledger("add notifications")
    ledger.progress["indexed_paths"] = ["src/components/NavMain.tsx", "src/stores/useTeamStore.ts"]
    ledger.task_ledger["pending_questions"] = [
        {
            "id": "D1",
            "axis": "display_surface",
            "multi_select": False,
            "options": [
                {
                    "id": "nav",
                    "label": "NavMain",
                    "implies": "MODIFY src/components/NavMain.tsx",
                    "implies_paths": ["src/components/NavMain.tsx"],
                },
                {"id": "other", "label": "Other", "implies": "MODIFY other.tsx", "implies_paths": ["other.tsx"]},
            ],
        }
    ]
    ingest_answers(ledger, {"D1": ["nav"]})
    first = list((ledger.task_ledger.get("winning_design") or {}).get("files") or [])
    assert "src/components/NavMain.tsx" in first
    ledger.task_ledger["pending_questions"] = [
        {
            "id": "D2",
            "axis": "state_owner",
            "multi_select": False,
            "options": [
                {
                    "id": "store",
                    "label": "Store",
                    "implies": "MODIFY src/stores/useTeamStore.ts",
                    "implies_paths": ["src/stores/useTeamStore.ts"],
                },
                {"id": "skip", "label": "Skip", "implies": "", "implies_paths": []},
            ],
        }
    ]
    ingest_answers(ledger, {"D2": ["store"]})
    files = list((ledger.task_ledger.get("winning_design") or {}).get("files") or [])
    assert "src/components/NavMain.tsx" in files
    assert "src/stores/useTeamStore.ts" in files
