"""Latency guards for the device (editor hook) retrieval paths.

Covers the fixes that keep /extension/context and /extension/work/ticket
inside the Claude Code hook budgets: SQLite read-connection reuse and the
(project_id, file_path, status) index, concurrent Voyage/search fan-out,
the LLM-free ``fast`` mode, and the ticket code-target cache.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.intelligence.coverage_pack import rerank_per_obligation
from app.intelligence.obligation_planner import Obligation, RetrievalPlan, plan_obligations
from app.intelligence.retrieval_orchestrator import RetrievalBudget, RetrievalOrchestrator
from app.intelligence.store import IntelligenceStore


# --- SQLite store -------------------------------------------------------------


def test_store_reuses_one_read_connection_per_thread(tmp_path) -> None:
    store = IntelligenceStore(tmp_path / "intel.db")
    store.fetchall("SELECT 1")
    first = store._read_conn()  # noqa: SLF001
    store.fetchone("SELECT 1")
    assert store._read_conn() is first  # noqa: SLF001

    other: list[object] = []
    t = threading.Thread(target=lambda: other.append(store._read_conn()))  # noqa: SLF001
    t.start()
    t.join()
    assert other[0] is not first


def test_store_reads_see_writes_from_other_connections(tmp_path) -> None:
    store = IntelligenceStore(tmp_path / "intel.db")
    assert store.fetchone("SELECT COUNT(*) FROM symbols")[0] == 0
    # A write through a separate connection (as index workers do) must be
    # visible to the cached read connection on the next call.
    store.execute(
        "INSERT INTO symbols (symbol_id, project_id, file_id, file_path, kind, name,"
        " qualified_name, start_line, end_line, signature_hash)"
        " VALUES ('s1', 'p', 'f', 'a.go', 'function', 'X', 'a.X', 1, 2, 'h')"
    )
    assert store.fetchone("SELECT COUNT(*) FROM symbols")[0] == 1


def test_symbol_path_lookups_use_path_status_index(tmp_path) -> None:
    store = IntelligenceStore(tmp_path / "intel.db")
    plan = store.fetchall(
        "EXPLAIN QUERY PLAN SELECT * FROM symbols WHERE project_id = ? AND file_path = ?"
        " AND status = 'active' AND start_line <= ? AND end_line >= ?"
        " ORDER BY (end_line - start_line) ASC LIMIT 1",
        ("p", "a.go", 5, 5),
    )
    detail = " ".join(str(row[3]) for row in plan)
    assert "idx_symbols_path_status" in detail


# --- Voyage fan-out -------------------------------------------------------------


@pytest.mark.asyncio
async def test_rerank_per_obligation_calls_run_concurrently() -> None:
    plan = RetrievalPlan(
        intent="general",
        entities=[],
        path_hints=[],
        language_hints=[],
        channels=[],
        obligations=[
            Obligation(id=f"o{i}", description=f"part {i}", search_terms=[f"t{i}"])
            for i in range(4)
        ],
    )
    candidates = [
        {"file_path": f"f{i}.go", "evidence_id": f"e{i}", "symbol_id": f"s{i}", "text": f"t{i}"}
        for i in range(4)
    ]

    async def slow_rerank(query, rows, *, top_k):
        await asyncio.sleep(0.2)
        # Score the row matching this obligation's term highest.
        idx = int(query.rsplit("part ", 1)[1])
        return [(f"s{idx}", 0.9)] + [(r["symbol_id"], 0.1) for r in rows if r["symbol_id"] != f"s{idx}"]

    started = time.perf_counter()
    out = await rerank_per_obligation(
        query="q", plan=plan, candidates=candidates, voyage_rerank=slow_rerank, top_k=8
    )
    elapsed = time.perf_counter() - started
    assert elapsed < 0.6, f"4 rerank calls took {elapsed:.2f}s -- not concurrent"
    assert {r["symbol_id"] for r in out} == {"s0", "s1", "s2", "s3"}
    # Each candidate keeps the tag of the obligation that scored it highest.
    by_id = {r["symbol_id"]: r for r in out}
    assert "obligation:o2" in by_id["s2"]["match_channels"]


# --- Orchestrator ---------------------------------------------------------------


class _CountingGateway:
    def __init__(self) -> None:
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    async def plan_obligations(self, query):
        self.calls += 1
        return None  # falls back to the heuristic plan


async def _search_fn(project_id, query, **kwargs):
    return [{"file_path": "a.go", "start_line": 1, "end_line": 2, "text": query, "symbol_id": "s-" + query}]


@pytest.mark.asyncio
async def test_orchestrator_llm_plan_false_skips_llm_planning() -> None:
    gateway = _CountingGateway()
    orch = RetrievalOrchestrator(search_fn=_search_fn, gateway=gateway)
    await orch.retrieve(project_id=uuid4(), query="where is the stream key checked", llm_plan=False)
    assert gateway.calls == 0

    await orch.retrieve(project_id=uuid4(), query="where is the stream key checked")
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_orchestrator_runs_primary_and_obligation_searches_concurrently() -> None:
    query = "where is the stream key validated and which handler rejects a second broadcaster"
    assert plan_obligations(query).obligations, "test query must yield obligation searches"
    in_flight = {"now": 0, "max": 0}
    order: list[str] = []

    async def search_fn(project_id, q, **kwargs):
        order.append(q)
        in_flight["now"] += 1
        in_flight["max"] = max(in_flight["max"], in_flight["now"])
        await asyncio.sleep(0.05)
        in_flight["now"] -= 1
        return await _search_fn(project_id, q)

    orch = RetrievalOrchestrator(
        search_fn=search_fn,
        budget=RetrievalBudget(max_search_calls=6, max_wall_ms=5000, max_obligation_searches=4),
    )
    result = await orch.retrieve(project_id=uuid4(), query=query, llm_plan=False)
    assert order[0] == query  # primary search is still issued (and collected) first
    assert in_flight["max"] > 1
    assert result.search_calls <= 6


# --- Assembler fast mode ----------------------------------------------------------


class _StopAssemble(Exception):
    pass


@pytest.mark.asyncio
async def test_assembler_fast_mode_disables_llm_planning(monkeypatch) -> None:
    from app.context import assembler as assembler_mod
    from app.intelligence import retrieval_orchestrator as orch_mod

    captured: dict = {}

    async def fake_retrieve(self, **kwargs):
        captured.update(kwargs)
        raise _StopAssemble

    monkeypatch.setattr(orch_mod.RetrievalOrchestrator, "retrieve", fake_retrieve)
    monkeypatch.setattr(assembler_mod.settings, "retrieval_orchestrator_enabled", True, raising=False)
    asm = assembler_mod.ContextAssembler(query_service=SimpleNamespace(search=None, _repo=None))

    for fast, expected in ((True, False), (False, True)):
        captured.clear()
        with pytest.raises(_StopAssemble):
            await asm.assemble(
                user_id=uuid4(),
                project_id=uuid4(),
                query="where is the stream key checked",
                include_memory=False,
                include_work=False,
                fast=fast,
            )
        assert captured["llm_plan"] is expected


# --- Ticket snapshot code-target cache ---------------------------------------------


def _snapshot_service(monkeypatch, tmp_path, *, title: str = "Fix stream key check"):
    from app.intelligence import dependencies
    from app.work.recall import live_snapshot

    monkeypatch.setattr(dependencies, "_store", IntelligenceStore(tmp_path / "intel.db"))
    svc = live_snapshot.JiraLiveSnapshotService(session=None)
    entity = SimpleNamespace(
        title=title,
        status="Open",
        body_raw="Reject empty stream keys",
        external_url=None,
        external_id="X-1",
        metadata_json={"issue_key": "X-1"},
    )

    async def resolve(*a, **k):
        return entity, None

    async def expand_work(e):
        return {"derived": {"requirements": ["reject empty keys"]}}

    async def no_oauth(*a, **k):
        return None

    calls: list[dict] = []

    async def assemble(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            symbols=[{"file_path": "core/rtmp.go", "qualified_name": "handleConn", "lines": "10-20", "score": 0.8}],
            confidence=0.7,
        )

    monkeypatch.setattr(svc._anchor, "resolve", resolve)  # noqa: SLF001
    monkeypatch.setattr(svc._expander, "expand_work", expand_work)  # noqa: SLF001
    monkeypatch.setattr(svc._oauth, "get_by_provider", no_oauth)  # noqa: SLF001
    monkeypatch.setattr(svc._assembler, "assemble", assemble)  # noqa: SLF001
    monkeypatch.setattr(svc._permissions, "assert_can_view", lambda *a, **k: None)  # noqa: SLF001
    return svc, entity, calls


@pytest.mark.asyncio
async def test_ticket_snapshot_caches_code_targets_until_ticket_or_index_changes(
    monkeypatch, tmp_path
) -> None:
    svc, entity, calls = _snapshot_service(monkeypatch, tmp_path)
    project_id, user_id = uuid4(), str(uuid4())
    kwargs = dict(user_id=user_id, work_key="X-1", fast=True, code_cache_ttl_seconds=60, index_generation=3)

    first = await svc.build_snapshot(project_id, **kwargs)
    second = await svc.build_snapshot(project_id, **kwargs)
    assert len(calls) == 1
    assert calls[0]["fast"] is True
    assert first["code_targets"] == second["code_targets"]
    assert second["code_targets"][0]["file_path"] == "core/rtmp.go"
    assert second["work_context"]["title"] == "Fix stream key check"

    # Mutating the returned targets must not poison the cache.
    second["code_targets"][0]["file_path"] = "mutated.go"
    third = await svc.build_snapshot(project_id, **kwargs)
    assert third["code_targets"][0]["file_path"] == "core/rtmp.go"
    assert len(calls) == 1

    # A reindex (new generation) or an edited ticket recomputes.
    await svc.build_snapshot(project_id, **{**kwargs, "index_generation": 4})
    assert len(calls) == 2
    entity.title = "Fix stream key check (edited)"
    await svc.build_snapshot(project_id, **{**kwargs, "index_generation": 4})
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_ticket_snapshot_without_cache_always_recomputes(monkeypatch, tmp_path) -> None:
    svc, _entity, calls = _snapshot_service(monkeypatch, tmp_path)
    project_id, user_id = uuid4(), str(uuid4())
    await svc.build_snapshot(project_id, user_id=user_id, work_key="X-1")
    await svc.build_snapshot(project_id, user_id=user_id, work_key="X-1")
    assert len(calls) == 2
    assert calls[0]["fast"] is False


@pytest.mark.asyncio
async def test_ticket_snapshot_over_budget_returns_ticket_and_fills_cache_in_background(
    monkeypatch, tmp_path
) -> None:
    import asyncio
    import contextlib

    from app.db import session as db_session
    from app.work.recall import live_snapshot

    svc, _entity, calls = _snapshot_service(monkeypatch, tmp_path)
    fast_assemble = svc._assembler.assemble  # noqa: SLF001

    async def slow_assemble(**kwargs):
        await asyncio.sleep(0.2)
        return await fast_assemble(**kwargs)

    monkeypatch.setattr(svc._assembler, "assemble", slow_assemble)  # noqa: SLF001

    @contextlib.asynccontextmanager
    async def fake_session():
        yield "background-session"

    monkeypatch.setattr(db_session, "async_session_factory", fake_session)
    project_id, user_id = uuid4(), str(uuid4())
    kwargs = dict(
        user_id=user_id, work_key="X-1", fast=True, code_cache_ttl_seconds=60,
        index_generation=3, code_budget_seconds=0.01,
    )

    first = await svc.build_snapshot(project_id, **kwargs)
    assert first["code_targets"] == []
    assert first["code_targets_pending"] is True
    assert first["work_context"]["title"] == "Fix stream key check"

    await asyncio.gather(*live_snapshot._BACKGROUND)  # noqa: SLF001
    assert calls[0]["db_session"] == "background-session"  # not the request's session

    second = await svc.build_snapshot(project_id, **kwargs)
    assert second["code_targets_pending"] is False
    assert second["code_targets"][0]["file_path"] == "core/rtmp.go"
    assert len(calls) == 1  # cache hit, no second retrieval


def test_format_ticket_says_when_code_targets_are_pending() -> None:
    from app.services.claude_code_tools import format_ticket

    text = format_ticket({"work_key": "X-1", "work_context": {"title": "T"}, "code_targets": [], "code_targets_pending": True})
    assert "still being located" in text
