"""Phase 0/1/3 core correctness and evidence fidelity tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.language_capabilities import (
    capability_for_language,
    project_language_capabilities,
)
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import IngestService, QueryService, ScanService
from app.intelligence.store import IntelligenceStore


def _repo(tmp_path: Path) -> IntelligenceRepository:
    store = IntelligenceStore(tmp_path / "intel.db")
    return IntelligenceRepository(store)


def _index_sample(repo: IntelligenceRepository, project_id: str, tmp_path: Path) -> None:
    root = tmp_path / "src"
    root.mkdir()
    (root / "app.py").write_text(
        'def retry_payment(order_id: str) -> None:\n    """Retry a failed charge."""\n    return None\n',
        encoding="utf-8",
    )
    payload = ScanService().build_index_payload(project_id=project_id, root_path=str(root))
    chunks = build_chunks_for_symbols(
        project_id=project_id,
        symbols=payload["symbols"],
        language_by_path={f["path"]: f.get("language") for f in payload["files"]},
        file_sources=payload.get("file_sources"),
        source_stream_by_path={f["path"]: f.get("source_stream") for f in payload["files"]},
    )
    repo.apply_batch(
        project_id=project_id,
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
        chunks=chunks,
        source_stream="local",
        replace_snapshot=True,
    )


def test_chunk_insert_preserves_evidence_envelope(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)

    chunks = repo.list_active_code_chunks(project_id)
    assert chunks
    assert all(c.get("chunk_id") for c in chunks)
    row = repo._store.fetchone(
        "SELECT evidence_id, evidence_json FROM code_chunks WHERE project_id = ? LIMIT 1",
        (project_id,),
    )
    assert row is not None
    assert row["evidence_id"]
    assert "chunk" in (row["evidence_json"] or "")


def test_search_chunks_fts_keeps_passage_fields(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)

    hits = repo.search_chunks_fts(project_id, "retry_payment", limit=5)
    assert hits
    hit = hits[0]
    assert hit.get("chunk_id")
    assert hit.get("chunk_text")
    assert hit.get("chunk_start_line") is not None
    assert hit.get("chunk_end_line") is not None
    assert hit.get("evidence_id")


@pytest.mark.asyncio
async def test_query_search_preserves_passage_and_supports_ablation(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)
    query = QueryService(repo)

    hits = await query.search(UUID(project_id), "retry_payment", mode="lexical")
    assert hits
    channels = hits[0].get("match_channels") or []
    assert channels
    assert "sparse" not in channels

    ablated = await query.search(
        UUID(project_id),
        "retry_payment",
        mode="lexical",
        disabled_channels={"bm25", "sparse"},
    )
    for hit in ablated:
        assert "bm25" not in (hit.get("match_channels") or [])


def test_latest_manifest_read_path(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)

    manifests = repo.list_latest_manifests(project_id)
    assert manifests
    assert manifests[0]["source_stream"] == "local"
    assert manifests[0]["index_generation"] == 1
    latest = repo.get_latest_manifest(project_id, source_stream="local")
    assert latest is not None
    assert latest["batch_seq"] == 1


def test_language_capability_reporting(tmp_path: Path):
    python = capability_for_language("python")
    assert python.tier == "structural"
    assert python.parser_available is True

    csharp = capability_for_language("csharp")
    assert csharp.tier == "detected"
    assert csharp.parser_available is False

    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)
    report = project_language_capabilities(
        file_rows=repo.list_files(project_id),
        symbol_rows=repo.list_active_symbols(project_id),
    )
    assert report["languages"]
    assert any(lang["language"] == "python" for lang in report["languages"])
    assert report["registry"]


def test_vector_reconcile_marks_missing_ready_pending(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    _index_sample(repo, project_id, tmp_path)

    symbols = repo.list_active_symbols_detailed(project_id)
    assert symbols
    sid = symbols[0]["symbol_id"]
    repo.update_symbol_vector_state(project_id, sid, embed_text_hash="abc", status="ready")

    class _FakeStore:
        def find_missing_points(self, point_ids, *, batch_size=128):
            return list(point_ids)

    ingest = IngestService(repo)
    with patch("app.intelligence.services.get_vector_store", return_value=_FakeStore()):
        missing = ingest.reconcile_vector_integrity(UUID(project_id))
    assert missing >= 1
    refreshed = repo.list_symbols_by_ids(project_id, [sid])[0]
    assert refreshed["vector_status"] == "pending"


def test_hybrid_path_delete_preserves_local_ahead(tmp_path: Path):
    repo = _repo(tmp_path)
    project_id = str(uuid4())
    repo.ensure_project(project_id)
    repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="m1",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "wip.py",
                "content_hash": "localhash",
                "language": "python",
                "source_stream": "agent",
                "local_hash": "localhash",
                "remote_hash": "remotehash",
            }
        ],
        symbols=[],
        edges=[],
        chunks=[],
        source_stream="agent",
        replace_snapshot=False,
    )
    repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="m2",
        index_generation=1,
        status="ready_structural",
        deleted_paths=["wip.py"],
        deleted_symbol_ids=[],
        renames=[],
        files=[],
        symbols=[],
        edges=[],
        chunks=[],
        source_stream="github",
        replace_snapshot=False,
    )
    files = repo.list_files(project_id)
    assert any(f["path"] == "wip.py" for f in files)
