"""Unbounded CHANGE SET closure: no hop truncation, hubs, silent deps, scope."""

from __future__ import annotations

import inspect
from uuid import uuid4

from app.planning.blast_radius import (
    _layer_for_path,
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

    def list_symbols_in_file(self, project_id: str, path: str, limit: int = 40) -> list[dict]:
        return [s for s in self.symbols.values() if s.get("file_path") == path][:limit]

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
    assert "envelope" in out["apps/admin/dashboard.py"]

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
    ledger = new_ledger("add retry for failed enrichments; update config")
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[{"symbol_id": "q", "file_path": "backend/app/index/enrichment_queue.py"}],
        indexed_files=set(files),
    )
    paths = ledger.change_set_paths()
    assert "backend/tests/test_enrichment_queue.py" in paths
    # Config substring sweep removed — reasoner proposes config paths via tools.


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


def test_tsx_connector_route_is_ui_not_api():
    assert _layer_for_path("src/routes/connector/AppsFlyer.tsx") == "ui"
    assert _layer_for_path("backend/app/api/routes/chat.py") == "api"


def test_spa_fanout_constraints_prune_connectors_and_types_trap():
    files = [
        "src/components/NavMain.tsx",
        "src/stores/useTeamStore.ts",
        "src/pages/TeamInvitations.tsx",
        "src/hooks/use-toast.ts",
        "src/layouts/PrivateLayout.tsx",
        "src/pages/Connections.tsx",
        "src/routes/connector/AppsFlyer.tsx",
        "src/routes/connector/Mixpanel.tsx",
        "src/App.tsx",
        "src/ai-chatbot/types.ts",
        "src/routes/connector/test_AppsFlyer.tsx",
    ]
    symbols = [
        {"symbol_id": f"s{i}", "file_path": p, "name": p.rsplit("/", 1)[-1].split(".")[0]}
        for i, p in enumerate(files)
    ]
    repo = FakeRepo(files=files, symbols=symbols, edges=[])
    ledger = new_ledger(
        "add in-app notifications; do not edit every connector; prefer extending NavMain and useTeamStore"
    )
    ledger.task_ledger["winning_design"] = {
        "name": "NavMain + store",
        "files": [
            "src/components/NavMain.tsx",
            "src/stores/useTeamStore.ts",
            "src/pages/TeamInvitations.tsx",
        ],
        "implies": "MODIFY src/components/NavMain.tsx src/stores/useTeamStore.ts src/pages/TeamInvitations.tsx",
    }
    ledger.task_ledger["competing_designs"]["B"] = {"name": "(rejected)", "summary": "rejected", "files": []}
    seed_hits = [{"symbol_id": f"s{i}", "file_path": p} for i, p in enumerate(files)]
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=seed_hits,
        indexed_files=set(files),
    )
    modify = {e["path"] for e in ledger.task_ledger["change_set"]["modify"]}
    read = {e["path"] for e in ledger.task_ledger["change_set"]["read"]}
    create = {e["path"] for e in ledger.task_ledger["change_set"]["create"]}
    connectors = {p for p in modify if "/connector/" in p and "test_" not in p}
    assert "src/components/NavMain.tsx" in modify
    assert "src/stores/useTeamStore.ts" in modify
    assert "src/pages/TeamInvitations.tsx" in modify
    assert len(connectors) <= 1
    assert "src/ai-chatbot/types.ts" not in modify
    assert "src/ai-chatbot/types.ts" not in read
    assert "src/routes/connector/test_AppsFlyer.tsx" not in modify
    assert "src/routes/connector/test_AppsFlyer.tsx" not in read
    assert not create
    coverage = ledger.task_ledger["layer_coverage"]
    assert coverage["model"]["state"] == "not_applicable"
    assert coverage["service"]["state"] == "not_applicable"


def test_named_path_grounding_thin_seeds():
    files = [
        "src/components/NavMain.tsx",
        "src/stores/useTeamStore.ts",
        "src/pages/TeamInvitations.tsx",
        "src/hooks/use-toast.ts",
        "src/layouts/PrivateLayout.tsx",
        "src/routes/connector/AppsFlyer.tsx",
        "src/routes/connector/Mixpanel.tsx",
        "src/App.tsx",
        "src/ai-chatbot/types.ts",
    ]
    symbols = [
        {"symbol_id": f"s{i}", "file_path": p, "name": p.rsplit("/", 1)[-1].split(".")[0]}
        for i, p in enumerate(files)
    ]
    repo = FakeRepo(files=files, symbols=symbols, edges=[])
    ledger = new_ledger(
        "Extend existing feedback patterns (useToast + MainNav) into in-app "
        "notifications. Prefer extending useAppStore and MainNav over editing every connector."
    )
    ledger.progress["semantic_parse"] = {
        "grounding": {"impl_seeds": ["src/components/NavMain.tsx", "src/stores/useTeamStore.ts"]},
    }
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[
            {"symbol_id": "s0", "file_path": "src/components/NavMain.tsx"},
            {"symbol_id": "s1", "file_path": "src/stores/useTeamStore.ts"},
        ],
        indexed_files=set(files),
    )
    modify = {e["path"] for e in ledger.task_ledger["change_set"]["modify"]}
    create = {e["path"] for e in ledger.task_ledger["change_set"]["create"]}
    assert "src/components/NavMain.tsx" in modify
    assert "src/stores/useTeamStore.ts" in modify
    assert not create
    assert "src/ai-chatbot/types.ts" not in modify
    connectors = {p for p in modify if "/connector/" in p}
    assert not connectors
    assert not any(
        e.get("evidence", "").endswith(":1-1") for e in ledger.task_ledger["change_set"]["modify"]
    )


def test_tree_c_go_named_files_no_mass_handler_no_py():
    files = [
        "cmd/server/main.go",
        "internal/billing/worker.go",
        "internal/billing/service.go",
        "pkg/http/router.go",
        "internal/billing/handler.go",
        "internal/billing/handler_invoice.go",
        "internal/billing/handler_refund.go",
    ]
    symbols = [
        {"symbol_id": "main", "file_path": "cmd/server/main.go", "name": "main"},
        {"symbol_id": "worker", "file_path": "internal/billing/worker.go", "name": "Worker"},
        {"symbol_id": "svc", "file_path": "internal/billing/service.go", "name": "Service"},
        {"symbol_id": "rt", "file_path": "pkg/http/router.go", "name": "Router"},
        {"symbol_id": "h1", "file_path": "internal/billing/handler.go", "name": "Handler"},
        {"symbol_id": "h2", "file_path": "internal/billing/handler_invoice.go", "name": "InvoiceHandler"},
        {"symbol_id": "h3", "file_path": "internal/billing/handler_refund.go", "name": "RefundHandler"},
    ]
    repo = FakeRepo(files=files, symbols=symbols, edges=[])
    ledger = new_ledger("Extend Worker and Service in billing. Do not edit every handler.")
    ledger.progress["semantic_parse"] = {
        "grounding": {
            "impl_seeds": [
                "internal/billing/worker.go",
                "internal/billing/service.go",
            ]
        },
    }
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[
            {"symbol_id": "main", "file_path": "cmd/server/main.go"},
            {"symbol_id": "worker", "file_path": "internal/billing/worker.go"},
            {"symbol_id": "svc", "file_path": "internal/billing/service.go"},
        ],
        indexed_files=set(files),
    )
    modify = {e["path"] for e in ledger.task_ledger["change_set"]["modify"]}
    create = {e["path"] for e in ledger.task_ledger["change_set"]["create"]}
    assert "internal/billing/worker.go" in modify
    assert "internal/billing/service.go" in modify
    handlers = {p for p in modify if "handler" in p}
    assert len(handlers) <= 1
    assert not any(p.endswith(".py") for p in ledger.change_set_paths())
    assert not create
    assert ledger.task_ledger["layer_coverage"]["wiring"]["state"] == "not_applicable"


def test_tree_b_create_is_sibling_wire_is_reverse_importer():
    from pathlib import Path

    files = [
        "backend/app/index/enrichment_queue.py",
        "backend/app/index/worker.py",
        "backend/app/services/chat_service.py",
        "backend/app/api/routes/chat.py",
        "backend/app/api/router.py",
        "backend/app/db/models/chat_conversation.py",
        "backend/app/repositories/chat_repository.py",
        "backend/alembic/versions/20260806_0018_chat_canvas_content.py",
        "backend/tests/test_chat_service.py",
        "frontend/components/chat/chat-panel.tsx",
        "frontend/lib/api.ts",
    ]
    symbols = [
        {"symbol_id": "chat", "file_path": "backend/app/services/chat_service.py", "name": "ChatService"},
        {"symbol_id": "router", "file_path": "backend/app/api/router.py", "name": "include_router"},
        {"symbol_id": "q", "file_path": "backend/app/index/enrichment_queue.py", "name": "run"},
    ]
    edges = [
        {"from_symbol_id": "router", "to_symbol_id": "chat", "edge_type": "imports"},
    ]
    repo = FakeRepo(files=files, symbols=symbols, edges=edges)
    ledger = new_ledger("add notifications when enrichment fails")
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[{"symbol_id": "q", "file_path": "backend/app/index/enrichment_queue.py"}],
        indexed_files=set(files),
    )
    creates = ledger.task_ledger["change_set"]["create"]
    assert creates
    for entry in creates:
        analog = entry["pattern_from"]
        assert analog in set(files)
        assert str(Path(entry["path"]).parent).replace("\\", "/") == str(Path(analog).parent).replace("\\", "/")
        assert entry["path"] not in set(files)
    wires = {e["path"] for e in ledger.task_ledger["change_set"]["wire"]}
    analogs = {e["pattern_from"] for e in creates}
    if "backend/app/services/chat_service.py" in analogs:
        assert "backend/app/api/router.py" in wires
    assert not any(p.endswith(".py") is False and p.endswith(".go") for p in [e["path"] for e in creates])


def test_no_new_api_skips_unrelated_routes():
    files = [
        "backend/app/services/chat_service.py",
        "backend/app/api/routes/chat.py",
        "backend/app/api/router.py",
        "backend/app/index/worker.py",
    ]
    symbols = [
        {"symbol_id": "svc", "file_path": "backend/app/services/chat_service.py", "name": "ChatService"},
        {"symbol_id": "rt", "file_path": "backend/app/api/routes/chat.py", "name": "chat"},
    ]
    repo = FakeRepo(files=files, symbols=symbols, edges=[])
    ledger = new_ledger("extend ChatService; no new api")
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[{"symbol_id": "svc", "file_path": "backend/app/services/chat_service.py"}],
        indexed_files=set(files),
    )
    modify = {e["path"] for e in ledger.task_ledger["change_set"]["modify"]}
    create = {e["path"] for e in ledger.task_ledger["change_set"]["create"]}
    assert "backend/app/services/chat_service.py" in modify
    assert not any("/api/routes/" in p for p in create)
    assert "backend/app/api/routes/chat.py" not in modify


def test_same_suffix_directory_caps_without_english_phrase():
    files = [f"pkg/h{i}.go" for i in range(12)]
    symbols = [{"symbol_id": f"s{i}", "file_path": p, "name": f"H{i}"} for i, p in enumerate(files)]
    repo = FakeRepo(files=files, symbols=symbols, edges=[])
    ledger = new_ledger("extend pkg/h0.go")
    expand_until_fixed_point(
        ledger,
        project_id=str(uuid4()),
        repo=repo,
        seed_hits=[{"symbol_id": "s0", "file_path": "pkg/h0.go"}],
        indexed_files=set(files),
    )
    modify = {e["path"] for e in ledger.task_ledger["change_set"]["modify"] if e["path"].startswith("pkg/h")}
    assert "pkg/h0.go" in modify
    assert len(modify) <= 2


def test_path_matches_does_not_substring_team():
    from app.planning.constraints import path_matches_tokens

    assert path_matches_tokens("src/stores/useTeamStore.ts", ["useTeamStore"])
    assert not path_matches_tokens("src/stores/useTeamStore.ts", ["team"])
    assert path_matches_tokens("src/components/NavMain.tsx", ["src/components/NavMain.tsx"])
