"""Unbounded CHANGE SET closure: no hop truncation, hubs, silent deps, scope."""

from __future__ import annotations

import inspect
from uuid import uuid4

from app.planning.blast_radius import (
    expand_until_fixed_point,
    load_adjacency,
    walk_unbounded,
)
from app.planning.ledger import new_ledger


class FakeRepo:
    def __init__(
        self,
        *,
        files: list[str],
        symbols: list[dict],
        edges: list[dict],
        tests: dict[str, list[dict]] | None = None,
        generation: int = 1,
    ) -> None:
        self.files = files
        self.symbols = {s["symbol_id"]: s for s in symbols}
        self.edges = edges
        self.tests = tests or {}
        self.generation = generation
        self.edge_calls = 0

    def list_files(self, project_id: str) -> list[dict]:
        return [{"path": p} for p in self.files]

    def list_active_edges(self, project_id: str) -> list[dict]:
        self.edge_calls += 1
        return self.edges

    def get_symbol(self, project_id: str, sid: str) -> dict | None:
        return self.symbols.get(sid)

    def list_test_symbols_for_file(self, project_id: str, path: str) -> list[dict]:
        return self.tests.get(path, [])

    def get_last_index_generation(self, project_id: str, source_stream: str = "default") -> int:
        return self.generation


def _chain_repo() -> FakeRepo:
    files = [f"pkg/f{i}.py" for i in range(1, 6)]
    symbols = [
        {"symbol_id": f"s{i}", "file_path": f"pkg/f{i}.py", "name": f"fn{i}"}
        for i in range(1, 6)
    ]
    edges = [
        {"from_symbol_id": f"s{i}", "to_symbol_id": f"s{i+1}", "edge_type": "calls"}
        for i in range(1, 5)
    ]
    return FakeRepo(files=files, symbols=symbols, edges=edges)


def test_walk_unbounded_has_no_hop_parameter():
    params = inspect.signature(walk_unbounded).parameters
    assert "hops" not in params
    assert "limit" not in params
    assert "graph_limit" not in params


def test_five_hop_modify_chain_includes_all_files():
    repo = _chain_repo()
    pid = str(uuid4())
    in_scope, out, path_symbols = walk_unbounded(
        project_id=pid,
        seed_symbol_ids=["s1"],
        edges=repo.edges,
        repo=repo,
    )
    expected = {f"pkg/f{i}.py" for i in range(1, 6)}
    assert expected <= in_scope
    assert not out
    assert all(f"fn{i}" in path_symbols[f"pkg/f{i}.py"] for i in range(1, 6))

    ledger = new_ledger("extend the chain")
    expand_until_fixed_point(
        ledger,
        project_id=pid,
        repo=repo,
        seed_hits=[{"symbol_id": "s1", "file_path": "pkg/f1.py"}],
        indexed_files=set(repo.files),
    )
    modify = {
        e["path"]
        for e in ledger.task_ledger["change_set"]["modify"]
        if e["path"].startswith("pkg/f")
    }
    assert expected <= modify
    assert ledger.task_ledger["change_set_fixed_point"] is True


def test_demo_admin_is_out_of_scope_with_reason():
    repo = FakeRepo(
        files=["pkg/core.py", "apps/admin/dashboard.py"],
        symbols=[
            {"symbol_id": "core", "file_path": "pkg/core.py", "name": "run"},
            {"symbol_id": "admin", "file_path": "apps/admin/dashboard.py", "name": "page"},
        ],
        edges=[{"from_symbol_id": "core", "to_symbol_id": "admin", "edge_type": "imports"}],
    )
    pid = str(uuid4())
    in_scope, out, _ = walk_unbounded(
        project_id=pid,
        seed_symbol_ids=["core"],
        edges=repo.edges,
        repo=repo,
    )
    assert "pkg/core.py" in in_scope
    assert "apps/admin/dashboard.py" not in in_scope
    assert "apps/admin/dashboard.py" in out
    assert "demo" in out["apps/admin/dashboard.py"] or "unrelated" in out["apps/admin/dashboard.py"]

    ledger = new_ledger("touch core")
    expand_until_fixed_point(
        ledger,
        project_id=pid,
        repo=repo,
        seed_hits=[{"symbol_id": "core", "file_path": "pkg/core.py"}],
        indexed_files=set(repo.files),
    )
    paths = ledger.change_set_paths()
    assert "apps/admin/dashboard.py" not in paths
    assert ledger.progress.get("out_of_scope", {}).get("apps/admin/dashboard.py")


def test_hub_logger_does_not_pull_unrelated_callers():
    symbols = [
        {"symbol_id": "seed", "file_path": "pkg/queue.py", "name": "run_job"},
        {"symbol_id": "log", "file_path": "pkg/logger.py", "name": "get_logger"},
    ]
    edges = [{"from_symbol_id": "seed", "to_symbol_id": "log", "edge_type": "calls"}]
    files = ["pkg/queue.py", "pkg/logger.py"]
    for i in range(20):
        sid = f"extra{i}"
        files.append(f"pkg/extra{i}.py")
        symbols.append({"symbol_id": sid, "file_path": f"pkg/extra{i}.py", "name": f"extra{i}"})
        edges.append({"from_symbol_id": sid, "to_symbol_id": "log", "edge_type": "calls"})
    repo = FakeRepo(files=files, symbols=symbols, edges=edges)
    pid = str(uuid4())
    in_scope, _, _ = walk_unbounded(
        project_id=pid,
        seed_symbol_ids=["seed"],
        edges=repo.edges,
        repo=repo,
    )
    extras = {p for p in in_scope if p.startswith("pkg/extra")}
    assert not extras
    ledger = new_ledger("retry jobs")
    expand_until_fixed_point(
        ledger,
        project_id=pid,
        repo=repo,
        seed_hits=[{"symbol_id": "seed", "file_path": "pkg/queue.py"}],
        indexed_files=set(files),
    )
    assert not any(p.startswith("pkg/extra") for p in ledger.change_set_paths())
    assert "pkg/queue.py" in ledger.change_set_paths()


def test_silent_tests_and_config_added_without_graph_edge():
    files = [
        "backend/app/index/enrichment_queue.py",
        "backend/tests/test_enrichment_queue.py",
        "backend/app/config.py",
        "backend/.env.example",
    ]
    repo = FakeRepo(
        files=files,
        symbols=[{"symbol_id": "q", "file_path": "backend/app/index/enrichment_queue.py", "name": "run"}],
        edges=[],
        tests={
            "backend/app/index/enrichment_queue.py": [
                {"file_path": "backend/tests/test_enrichment_queue.py", "name": "test_run"}
            ]
        },
    )
    ledger = new_ledger("add retry for failed enrichments")
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[{"symbol_id": "q", "file_path": "backend/app/index/enrichment_queue.py"}],
        indexed_files=set(files),
    )
    paths = ledger.change_set_paths()
    assert "backend/tests/test_enrichment_queue.py" in paths
    assert "backend/app/config.py" in paths or "backend/.env.example" in paths


def test_adjacency_cached_not_listed_per_expand_pass():
    repo = _chain_repo()
    pid = str(uuid4())
    load_adjacency(repo, pid)
    load_adjacency(repo, pid)
    expand_until_fixed_point(
        new_ledger("chain"),
        project_id=pid,
        repo=repo,
        seed_hits=[{"symbol_id": "s1", "file_path": "pkg/f1.py"}],
        indexed_files=set(repo.files),
    )
    assert repo.edge_calls == 1
