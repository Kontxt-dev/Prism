"""Unified contextual enrichment pipeline tests."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.config import settings
from app.index.enrichment_queue import (
    ENRICH_CHUNK_CONTEXT_QUEUE,
    ENRICH_CHUNK_QUEUE,
    _process_chunk_embed_job,
    schedule_semantic_enrichment,
)


@pytest.mark.asyncio
async def test_schedule_semantic_enqueues_context_before_chunk_embed(monkeypatch):
    project_id = uuid4()
    monkeypatch.setattr(settings, "contextual_enrichment_enabled", True)

    mock_redis = AsyncMock()
    mock_redis.sadd = AsyncMock(return_value=1)
    mock_redis.expire = AsyncMock()
    mock_redis.xadd = AsyncMock()
    mock_redis.set = AsyncMock(return_value=True)

    intel = MagicMock()
    intel.list_active_symbols_detailed.return_value = []
    intel.list_active_code_chunks.return_value = [
        {"chunk_id": "c1", "vector_status": "pending", "context_status": "pending"}
    ]
    intel.list_chunk_context_file_paths.return_value = ["svc.py"]
    intel.count_semantic_lag.return_value = 1

    mock_session = MagicMock()
    mock_project = MagicMock()
    mock_project.index_status = "indexing_structural"
    mock_project.enrichment_total = 0
    mock_project.enrichment_completed = 0
    mock_project.index_generation = 1

    with (
        patch("app.index.enrichment_queue.get_redis", return_value=mock_redis),
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch("app.index.enrichment_queue._ensure_group", new=AsyncMock()),
        patch("app.index.enrichment_queue.async_session_factory") as mock_factory,
        patch("app.index.enrichment_queue._clear_pending_project", new=AsyncMock()),
        patch("app.index.enrichment_queue.enqueue_summaries", new=AsyncMock()) as mock_sum,
        patch("app.index.enrichment_queue.enqueue_symbol_embeddings", new=AsyncMock()) as mock_sym,
        patch(
            "app.index.enrichment_queue.enqueue_chunk_context_files", new=AsyncMock()
        ) as mock_ctx,
        patch(
            "app.index.enrichment_queue.enqueue_chunk_embeddings", new=AsyncMock()
        ) as mock_chunk,
        patch("app.index.enrichment_queue.enqueue_graph", new=AsyncMock()) as mock_graph,
    ):
        mock_repo = MagicMock()
        mock_repo.get_by_id = AsyncMock(return_value=mock_project)
        mock_factory.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_factory.return_value.__aexit__ = AsyncMock(return_value=False)
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()

        with patch("app.index.enrichment_queue.ProjectRepository", return_value=mock_repo):
            await schedule_semantic_enrichment(project_id, 1)

    mock_ctx.assert_awaited_once()
    mock_chunk.assert_not_awaited()
    mock_sum.assert_awaited_once()
    mock_sym.assert_awaited_once()
    mock_graph.assert_awaited_once()


@pytest.mark.asyncio
async def test_chunk_embed_job_skips_pending_context(monkeypatch):
    project_id = uuid4()
    monkeypatch.setattr(settings, "contextual_enrichment_enabled", True)

    intel = MagicMock()
    intel.list_chunks_by_ids.return_value = [
        {
            "chunk_id": "c1",
            "text": "def foo(): pass",
            "context_status": "pending",
            "vector_status": "pending",
        }
    ]

    mock_redis = AsyncMock()
    mock_redis.srem = AsyncMock()

    with (
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch("app.index.enrichment_queue.get_redis", return_value=mock_redis),
        patch("app.index.enrichment_queue.IngestService") as mock_ingest_cls,
    ):
        await _process_chunk_embed_job(
            {"project_id": str(project_id), "chunk_ids": ["c1"]}
        )

    mock_ingest_cls.return_value.apply_chunk_embeddings_subset.assert_not_called()
    mock_redis.srem.assert_awaited()


@pytest.mark.asyncio
async def test_chunk_embed_job_runs_after_context_ready(monkeypatch):
    project_id = uuid4()
    monkeypatch.setattr(settings, "contextual_enrichment_enabled", True)

    intel = MagicMock()
    intel.list_chunks_by_ids.return_value = [
        {
            "chunk_id": "c1",
            "text": "def foo(): pass",
            "model_context": "Service helper.",
            "context_status": "ready",
            "vector_status": "pending",
        }
    ]

    mock_redis = AsyncMock()
    mock_redis.srem = AsyncMock()
    mock_ingest = MagicMock()
    mock_ingest.apply_chunk_embeddings_subset = AsyncMock()

    with (
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch("app.index.enrichment_queue.get_redis", return_value=mock_redis),
        patch("app.index.enrichment_queue.IngestService", return_value=mock_ingest),
        patch("app.index.enrichment_queue.update_enrichment_progress", new=AsyncMock()),
    ):
        await _process_chunk_embed_job(
            {"project_id": str(project_id), "chunk_ids": ["c1"]}
        )

    mock_ingest.apply_chunk_embeddings_subset.assert_awaited_once()
    chunks_arg = mock_ingest.apply_chunk_embeddings_subset.await_args.kwargs["chunks"]
    assert chunks_arg[0]["model_context"] == "Service helper."


def test_content_hash_change_resets_context_status(tmp_path):
    from app.intelligence.repository import IntelligenceRepository
    from app.intelligence.store import IntelligenceStore

    repo = IntelligenceRepository(IntelligenceStore(tmp_path / "intel.db"))
    pid = str(uuid4())
    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="root1",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[{"path": "svc.py", "content_hash": "f1", "language": "python"}],
        symbols=[],
        edges=[],
        chunks=[
            {
                "chunk_id": "c1",
                "file_path": "svc.py",
                "chunk_index": 0,
                "kind": "symbol_body",
                "language": "python",
                "start_line": 1,
                "end_line": 2,
                "content_hash": "hash1",
                "text": "def foo(): pass",
            }
        ],
        replace_snapshot=True,
    )
    with repo._store.connection() as conn:
        conn.execute(
            """
            UPDATE code_chunks
            SET context_status = 'ready', model_context = 'ctx', vector_status = 'ready'
            WHERE project_id = ? AND chunk_id = 'c1'
            """,
            (pid,),
        )
    repo.apply_batch(
        project_id=pid,
        batch_seq=2,
        merkle_root="root2",
        index_generation=2,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[{"path": "svc.py", "content_hash": "f2", "language": "python"}],
        symbols=[],
        edges=[],
        chunks=[
            {
                "chunk_id": "c1",
                "file_path": "svc.py",
                "chunk_index": 0,
                "kind": "symbol_body",
                "language": "python",
                "start_line": 1,
                "end_line": 3,
                "content_hash": "hash2",
                "text": "def foo(): return 1",
            }
        ],
    )
    row = repo.get_chunk(pid, "c1")
    assert row is not None
    assert row["content_hash"] == "hash2"
    assert row.get("context_status") == "pending"
    assert row.get("model_context") is None
    assert row.get("vector_status") == "pending"


@pytest.mark.asyncio
async def test_incremental_reenrich_skips_ready_context(monkeypatch):
    from app.index.enrichment_queue import schedule_contextual_reenrichment

    project_id = uuid4()
    monkeypatch.setattr(settings, "force_contextual_reenrich", False)

    intel = MagicMock()
    intel.reset_chunk_contexts_for_reenrich.return_value = 5
    intel.list_chunk_context_file_paths.return_value = []

    with (
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch(
            "app.index.enrichment_queue.schedule_semantic_enrichment", new=AsyncMock()
        ) as mock_schedule,
    ):
        result = await schedule_contextual_reenrichment(project_id, 1, force=False)

    intel.reset_chunk_contexts_for_reenrich.assert_not_called()
    mock_schedule.assert_awaited_once()
    assert result == 0


@pytest.mark.asyncio
async def test_enqueue_chunk_context_files_batches_by_file_batch(monkeypatch):
    from app.index.enrichment_queue import enqueue_chunk_context_files

    project_id = uuid4()
    monkeypatch.setattr(settings, "contextual_enrichment_file_batch", 4)

    intel = MagicMock()
    paths = [f"src/f{i}.py" for i in range(5)]
    intel.list_chunk_context_file_paths.return_value = paths

    mock_redis = AsyncMock()
    mock_redis.sadd = AsyncMock(return_value=1)
    mock_redis.expire = AsyncMock()
    xadd_payloads: list[dict] = []

    async def capture_xadd(_queue, payload):
        xadd_payloads.append(json.loads(payload["payload"]))

    mock_redis.xadd = AsyncMock(side_effect=capture_xadd)

    with (
        patch("app.index.enrichment_queue.get_redis", return_value=mock_redis),
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch("app.index.enrichment_queue._ensure_group", new=AsyncMock()),
    ):
        count = await enqueue_chunk_context_files(project_id)

    assert count == 5
    assert len(xadd_payloads) == 2
    assert len(xadd_payloads[0]["file_paths"]) == 4
    assert len(xadd_payloads[1]["file_paths"]) == 1


@pytest.mark.asyncio
async def test_context_batch_job_accepts_legacy_single_file_path(monkeypatch):
    from app.index.enrichment_queue import _process_chunk_context_batch_job

    project_id = uuid4()
    monkeypatch.setattr(settings, "contextual_enrichment_enabled", True)

    intel = MagicMock()
    intel.list_chunks_for_file_path.return_value = [
        {
            "chunk_id": "c1",
            "context_status": "ready",
            "vector_status": "pending",
        }
    ]

    mock_redis = AsyncMock()
    mock_redis.srem = AsyncMock()
    mock_ingest = MagicMock()
    mock_ingest.apply_chunk_contexts_batch = AsyncMock(return_value=1)

    with (
        patch("app.index.enrichment_queue.get_intelligence_repository", return_value=intel),
        patch("app.index.enrichment_queue.get_redis", return_value=mock_redis),
        patch("app.index.enrichment_queue.IngestService", return_value=mock_ingest),
        patch("app.index.enrichment_queue._project_root_path", new=AsyncMock(return_value="/root")),
        patch("app.index.enrichment_queue._acquire_file_lock", new=AsyncMock(return_value="tok")),
        patch("app.index.enrichment_queue._release_file_lock", new=AsyncMock()),
        patch("app.index.enrichment_queue.enqueue_chunk_embeddings", new=AsyncMock()),
        patch("app.index.enrichment_queue.update_enrichment_progress", new=AsyncMock()),
    ):
        await _process_chunk_context_batch_job(
            {"project_id": str(project_id), "file_path": "svc.py", "retry_count": 0}
        )

    mock_ingest.apply_chunk_contexts_batch.assert_awaited_once()
    assert mock_ingest.apply_chunk_contexts_batch.await_args.kwargs["file_paths"] == ["svc.py"]

