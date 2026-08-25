"""Phase 2: SCIP precise store, document indexing, Zoekt scoping, repo maps."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.intelligence.document_chunks import build_document_chunks, is_document_language
from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.repo_map import build_repo_map, personalized_pagerank
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.scip import load_precise_bundle
from app.intelligence.services import IngestService, QueryService, ScanService
from app.intelligence.store import IntelligenceStore
from app.intelligence.zoekt_scope import zoekt_repo_filter, zoekt_repo_name
from app.infrastructure.zoekt_client import ZoektMatch


def _repo(tmp_path: Path) -> IntelligenceRepository:
    store = IntelligenceStore(tmp_path / "intel.db")
    return IntelligenceRepository(store)


def test_document_languages_detected():
    assert is_document_language("markdown")
    assert is_document_language("yaml")
    assert is_document_language("json")
    assert not is_document_language("python")


def test_build_document_chunks_markdown_sections():
    source = "# Intro\nHello world.\n\n## Setup\nInstall deps.\n"
    chunks = build_document_chunks(
        project_id="p1",
        path="README.md",
        language="markdown",
        source=source,
    )
    assert len(chunks) >= 2
    assert all(c["symbol_id"] is None for c in chunks)
    assert any("Intro" in c["text"] for c in chunks)
    assert all(c["kind"] == "markdown_section" for c in chunks)


def test_scan_indexes_documents_end_to_end(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "svc.py").write_text(
        "def charge(order_id: str) -> None:\n    return None\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# Billing\n\nRetry payment flow lives in svc.py.\n",
        encoding="utf-8",
    )
    (root / "config.yaml").write_text("database:\n  url: postgres://local\n", encoding="utf-8")

    repo = _repo(tmp_path)
    pid = uuid4()
    payload = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    paths = {f["path"] for f in payload["files"]}
    assert "README.md" in paths
    assert "config.yaml" in paths
    assert payload["document_chunks"]
    assert any(c["file_path"] == "README.md" for c in payload["document_chunks"])

    ingest = IngestService(repo)
    ingest.apply_structural_batch(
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
    chunks = repo.list_active_code_chunks(str(pid))
    doc_chunks = [c for c in chunks if c.get("kind") in {"markdown_section", "config_section", "document_section"}]
    assert doc_chunks
    hits = repo.search_chunks_fts(str(pid), "payment", limit=10)
    assert any(h.get("file_path") == "README.md" for h in hits)


def test_precise_scip_json_store(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text(
        "def caller():\n    return callee()\n\ndef callee():\n    return 1\n",
        encoding="utf-8",
    )
    refs = {
        "references": [
            {
                "from_path": "a.py",
                "from_symbol": "caller",
                "to_path": "a.py",
                "to_symbol": "callee",
                "edge_type": "calls",
                "confidence": 0.99,
            }
        ],
        "precise_symbols": [
            {
                "scip_symbol": "local caller",
                "display_name": "caller",
                "kind": "definition",
                "file_path": "a.py",
                "start_line": 1,
                "end_line": 2,
            },
            {
                "scip_symbol": "local callee",
                "display_name": "callee",
                "kind": "definition",
                "file_path": "a.py",
                "start_line": 4,
                "end_line": 5,
            },
        ],
        "precise_occurrences": [
            {
                "scip_symbol": "local callee",
                "file_path": "a.py",
                "start_line": 2,
                "end_line": 2,
                "roles": 8,
                "is_definition": False,
            }
        ],
    }
    (root / ".prism").mkdir()
    (root / ".prism" / "precise_refs.json").write_text(json.dumps(refs), encoding="utf-8")

    repo = _repo(tmp_path)
    pid = uuid4()
    payload = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    assert payload["precise_symbols"]
    assert payload["precise_occurrences"]
    # Precise edges should be present in the structural graph payload.
    assert any(e.get("confidence_label") == "extracted" for e in payload["edges"])

    ingest = IngestService(repo)
    ingest.apply_structural_batch(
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
        precise_symbols=payload.get("precise_symbols"),
        precise_occurrences=payload.get("precise_occurrences"),
        replace_snapshot=True,
    )
    coverage = repo.count_precise_coverage(str(pid))
    assert coverage["precise_symbol_count"] >= 2
    assert coverage["precise_occurrence_count"] >= 1
    assert coverage["mapped_precise_symbol_count"] >= 1
    stored = repo.list_precise_symbols(str(pid))
    assert {s["display_name"] for s in stored} >= {"caller", "callee"}


def test_load_precise_bundle_from_scip_documents_json(tmp_path: Path):
    path = tmp_path / "index.scip.json"
    path.write_text(
        json.dumps(
            {
                "documents": [
                    {
                        "relative_path": "svc.py",
                        "occurrences": [
                            {
                                "symbol": "local Charge",
                                "symbol_roles": 1,
                                "range": [0, 0, 2, 0],
                            },
                            {
                                "symbol": "local save",
                                "symbol_roles": 8,
                                "range": [1, 4, 1, 8],
                            },
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    bundle = load_precise_bundle(path)
    assert bundle["precise_symbols"]
    assert bundle["precise_occurrences"]
    assert bundle["references"]


def test_personalized_pagerank_and_repo_map():
    symbols = [
        {"symbol_id": "a", "name": "AuthService", "qualified_name": "AuthService", "file_path": "auth.py", "kind": "class"},
        {"symbol_id": "b", "name": "login", "qualified_name": "AuthService.login", "file_path": "auth.py", "kind": "function"},
        {"symbol_id": "c", "name": "User", "qualified_name": "User", "file_path": "user.py", "kind": "class"},
        {"symbol_id": "d", "name": "save", "qualified_name": "User.save", "file_path": "user.py", "kind": "function"},
    ]
    edges = [
        {"from_symbol_id": "b", "to_symbol_id": "d", "edge_type": "calls"},
        {"from_symbol_id": "a", "to_symbol_id": "c", "edge_type": "uses"},
    ]
    ranks = personalized_pagerank(symbols, edges, personalization={"b": 1.0})
    assert ranks["b"] >= ranks["a"]
    repo_map = build_repo_map(
        symbols,
        edges,
        query_identifiers=["login"],
        limit_files=5,
        limit_symbols=5,
    )
    assert repo_map["seed_count"] >= 1
    assert repo_map["files"]
    assert repo_map["symbols"]
    assert repo_map["symbols"][0]["symbol_id"] in {"a", "b", "c", "d"}


def test_architecture_query_weights_map_channel():
    classification = classify_query("show architecture overview of modules")
    assert classification.query_class == QueryClass.ARCHITECTURE
    assert classification.weights.get("map", 0) >= 1.2


def test_zoekt_repo_filter_is_project_scoped():
    from app.intelligence.zoekt_scope import zoekt_repo_filter_candidates

    pid = "11111111-1111-1111-1111-111111111111"
    assert zoekt_repo_name(pid) == f"prism-{pid}"
    assert zoekt_repo_filter(pid) == f"repo:^prism-{pid}$"
    cands = zoekt_repo_filter_candidates(pid, extra_names=["owncast"])
    assert cands[0] == f"repo:^prism-{pid}$"
    assert f"repo:^{pid}$" in cands
    assert "repo:^owncast$" in cands


@pytest.mark.asyncio
async def test_search_passes_zoekt_repo_filter(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    repo = _repo(tmp_path)
    pid = uuid4()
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

    client = MagicMock()
    client.search = AsyncMock(
        return_value=[
            ZoektMatch(file_path="a.py", line=1, preview="def alpha():", score=2.0),
            ZoektMatch(file_path="missing.py", line=3, preview="orphan match", score=1.5),
        ]
    )
    with patch("app.intelligence.services.get_zoekt_client", return_value=client):
        hits = await QueryService(repo).search(pid, "alpha", limit=10, mode="lexical")
    client.search.assert_awaited()
    kwargs = client.search.await_args.kwargs
    assert kwargs.get("repo_filter") == zoekt_repo_filter(str(pid))
    # Passage-level Zoekt hit without symbol still surfaces.
    assert any(h.get("chunk_kind") == "zoekt_match" or h.get("file_path") == "a.py" for h in hits)


@pytest.mark.asyncio
async def test_repo_map_api_helper(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "auth.py").write_text(
        "class AuthService:\n    def login(self):\n        return True\n",
        encoding="utf-8",
    )
    (root / "user.py").write_text(
        "class User:\n    def save(self):\n        return None\n",
        encoding="utf-8",
    )
    repo = _repo(tmp_path)
    pid = uuid4()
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
    result = QueryService(repo).get_repo_map(pid, query="login architecture")
    assert result["files"] or result["symbols"]
