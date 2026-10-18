"""Robustness + Phase 4 accuracy layer tests."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.intelligence.context_packer import pack_evidence_context
from app.intelligence.errors import BatchSequenceGapError
from app.intelligence.evidence import make_chunk_evidence, make_symbol_evidence
from app.intelligence.integrity_reconciler import reconcile_index_integrity
from app.intelligence.iterative_retrieval import (
    build_expansion_queries,
    merge_iterative_hits,
    should_iterate,
)
from app.intelligence.query_planner import plan_retrieval
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import IngestService, QueryService, ScanService
from app.intelligence.store import IntelligenceStore
from app.work.adapters.jira.webhooks import JiraWebhookHandler


def _repo(tmp_path: Path) -> IntelligenceRepository:
    return IntelligenceRepository(IntelligenceStore(tmp_path / "intel.db"))


def test_batch_sequence_gap_rejected(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    repo.ensure_project(pid)
    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="a",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[],
        symbols=[],
        edges=[],
        source_stream="local",
        replace_snapshot=True,
    )
    with pytest.raises(BatchSequenceGapError) as exc:
        repo.apply_batch(
            project_id=pid,
            batch_seq=3,
            merkle_root="b",
            index_generation=2,
            status="ready_structural",
            deleted_paths=[],
            deleted_symbol_ids=[],
            renames=[],
            files=[],
            symbols=[],
            edges=[],
            source_stream="local",
            replace_snapshot=True,
        )
    assert exc.value.expected == 2
    assert exc.value.got == 3


def test_published_manifest_pointer(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    root = tmp_path / "src"
    root.mkdir()
    (root / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    payload = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    IngestService(repo).apply_structural_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root=payload["merkle_root"],
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload["files"],
        symbols=payload["symbols"],
        edges=payload["edges"],
        source_stream="local",
        file_sources=payload.get("file_sources"),
        replace_snapshot=True,
    )
    project = repo.get_project_index(pid)
    assert project is not None
    assert project.get("published_manifest_id")
    published = repo.get_published_manifest(pid)
    assert published is not None
    assert published["manifest_id"] == project["published_manifest_id"]


def test_evidence_envelope_has_extractor_version():
    env = make_symbol_evidence(
        project_id="p",
        source_stream="local",
        file_path="a.py",
        qualified_name="alpha",
        signature_hash="h",
        kind="function",
        start_line=1,
        end_line=2,
        symbol_id_value="s1",
    )
    payload = env.to_dict()
    assert payload["extractor_version"]
    assert payload["evidence_type"] == "symbol"
    assert "confidence_components" in payload

    chunk = make_chunk_evidence(
        project_id="p",
        source_stream="local",
        file_path="README.md",
        chunk_id_value="c1",
        kind="markdown_section",
        start_line=1,
        end_line=4,
        content_hash="abc",
    )
    assert chunk.extractor == "document_chunker"


def test_query_planner_cheap_first_for_identifiers():
    plan = plan_retrieval("AuthService.login", mode="hybrid")
    assert plan.classification.query_class.value == "identifier"
    assert "exact" in plan.channels
    assert plan.run_dense is True
    assert plan.allow_iterative is True


def test_query_planner_architecture_enables_map_graph():
    plan = plan_retrieval("show architecture overview of modules", mode="hybrid")
    assert plan.run_map is True
    assert plan.run_graph is True
    assert plan.allow_iterative is True


def test_iterative_retrieval_helpers():
    weak = [{"score": 0.01, "file_path": "a.py"}]
    assert should_iterate(weak) is True
    expansions = build_expansion_queries(
        [{"qualified_name": "AuthService.login", "file_path": "auth.py", "chunk_text": "def login"}],
        original_query="how does login work",
    )
    assert expansions
    merged = merge_iterative_hits(
        [{"symbol_id": "a", "score": 1.0}],
        [{"symbol_id": "b", "score": 0.5}],
        limit=5,
    )
    assert {m["symbol_id"] for m in merged} == {"a", "b"}


def test_context_packer_respects_budget():
    hits = [
        {
            "symbol_id": f"s{i}",
            "qualified_name": f"fn_{i}",
            "file_path": f"f{i % 3}.py",
            "start_line": i,
            "end_line": i + 2,
            "chunk_text": "x" * 400,
            "score": 1.0 / (i + 1),
            "evidence_id": f"e{i}",
        }
        for i in range(20)
    ]
    packed = pack_evidence_context(
        query="login flow",
        hits=hits,
        repo_map={"files": [{"file_path": "f0.py", "score": 1.0}], "symbols": []},
        query_class="feature",
        token_budget=1500,
    )
    assert packed["primary_evidence"]
    assert packed["token_estimate"] <= packed["token_budget"]
    assert "coverage" in packed


def test_context_packer_demotes_log_hits_from_primary():
    hits = [
        {
            "kind": "log",
            "hit_id": "log:1",
            "qualified_name": "TimeoutError in checkout",
            "file_path": "elasticsearch-log",
            "chunk_text": "Message: " + ("boom " * 200),
            "score": 0.99,
        },
        {
            "symbol_id": "s1",
            "qualified_name": "charge",
            "file_path": "app/pay.py",
            "start_line": 1,
            "end_line": 10,
            "chunk_text": "def charge():\n    return 1\n",
            "score": 0.9,
            "match_channels": ["log_stack_seed"],
        },
    ]
    packed = pack_evidence_context(
        query="checkout timeout",
        hits=hits,
        token_budget=2000,
    )
    primary_kinds = [p.get("kind") for p in packed["primary_evidence"]]
    assert "log" not in primary_kinds
    assert any(p.get("file_path") == "app/pay.py" for p in packed["primary_evidence"])
    assert any(r.get("kind") == "log" for r in packed["related_evidence"])


def test_integrity_reconciler_ok(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    root = tmp_path / "src"
    root.mkdir()
    (root / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    payload = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    IngestService(repo).apply_structural_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root=payload["merkle_root"],
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload["files"],
        symbols=payload["symbols"],
        edges=payload["edges"],
        source_stream="local",
        file_sources=payload.get("file_sources"),
        replace_snapshot=True,
    )
    report = reconcile_index_integrity(repo, pid)
    assert report["ok"] is True
    assert report["stats"]["symbols"] >= 1


@pytest.mark.asyncio
async def test_search_and_pack_context_end_to_end(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = uuid4()
    root = tmp_path / "src"
    root.mkdir()
    (root / "auth.py").write_text(
        "class AuthService:\n    def login(self):\n        return True\n",
        encoding="utf-8",
    )
    payload = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    IngestService(repo).apply_structural_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root=payload["merkle_root"],
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload["files"],
        symbols=payload["symbols"],
        edges=payload["edges"],
        source_stream="local",
        file_sources=payload.get("file_sources"),
        replace_snapshot=True,
    )
    qs = QueryService(repo)
    hits = await qs.search(pid, "AuthService login", limit=5, mode="hybrid")
    assert hits
    packed = qs.pack_context(pid, "AuthService login", hits, token_budget=4000)
    assert packed["primary_evidence"] or packed["related_evidence"]
    integrity = qs.reconcile_integrity(pid)
    assert "issue_count" in integrity


def test_jira_webhook_fails_closed_without_secret(monkeypatch: pytest.MonkeyPatch):
    from app.config import settings

    monkeypatch.setattr(settings, "jira_webhook_secret", None)
    handler = JiraWebhookHandler(session=None, binding_service=None)  # type: ignore[arg-type]
    assert handler.verify_signature(b"{}", signature=None) is False
