"""Tests for structural ingest scheduling enrichment."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.config import settings
from app.core.enums import IndexStatus
from app.index.enrichment_queue import (
    _lock_key,
    process_enrichment_queues_once,
    reconcile_stale_enrichment,
)
from app.index.structural_queue import (
    maybe_schedule_enrichment_after_structural,
    process_structural_queue_once,
)
from tests.conftest import auth_headers, register_user


def _sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "hello.py").write_text("def greet(name: str) -> str:\n    return name\n", encoding="utf-8")
    return repo


async def _drain_enrichment(max_jobs: int = 80) -> int:
    processed = 0
    for _ in range(max_jobs):
        if not await process_enrichment_queues_once():
            break
        processed += 1
    return processed


@pytest.fixture(autouse=True)
def _fast_queue_retries(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.index.structural_queue.RETRY_DELAYS_SEC", (0, 0, 0))
    monkeypatch.setattr("app.index.enrichment_queue.RETRY_DELAYS_SEC", (0, 0, 0))


@pytest.mark.asyncio
async def test_structural_batch_schedules_semantic_enrichment(client: AsyncClient, tmp_path: Path):
    _, token, _, _ = await register_user(client)
    repo = _sample_repo(tmp_path)

    project_res = await client.post(
        "/api/v1/registry/projects",
        headers=auth_headers(token),
        json={"name": "Enrich Repo", "root_path": str(repo)},
    )
    project_id = project_res.json()["id"]

    pair = await client.post(
        "/api/v1/agent/pair",
        headers=auth_headers(token),
        json={"name": "dev"},
    )
    device_token = pair.json()["device_token"]

    batch = {
        "project_id": project_id,
        "merkle_root": "merkle-root-1",
        "index_generation": 1,
        "batch_seq": 1,
        "status": "ready_structural",
        "has_more": False,
        "upserts": {
            "file_contents": [
                {
                    "path": "hello.py",
                    "content_hash": "file-hash",
                    "language": "python",
                    "content": "def greet(name: str) -> str:\n    return name\n",
                }
            ],
        },
        "deletes": {"paths": [], "symbol_ids": []},
        "renames": [],
        "vectors": [],
    }
    ingest = await client.post(
        "/api/v1/agent/index/batch",
        headers={"Authorization": f"Bearer {device_token}"},
        json=batch,
    )
    assert ingest.status_code == 202
    assert await process_structural_queue_once() is True

    status = await client.get(
        f"/api/v1/registry/projects/{project_id}/status",
        headers=auth_headers(token),
    )
    assert status.status_code == 200
    body = status.json()
    assert body["index_status"] == "indexing_semantic"
    assert body["enrichment_total"] >= 1
    assert body["enrichment_stage"] == "queued"

    await _drain_enrichment()

    status_after = await client.get(
        f"/api/v1/registry/projects/{project_id}/status",
        headers=auth_headers(token),
    )
    if settings.qdrant_enabled:
        assert status_after.json()["index_status"] == "ready_semantic"
        assert status_after.json()["enrichment_stage"] == "done"
    else:
        assert status_after.json()["index_status"] == "indexing_semantic"


@pytest.mark.asyncio
async def test_enrichment_waits_until_structural_pending_drains():
    project_id = uuid4()
    ensure = AsyncMock()

    with (
        patch(
            "app.index.structural_queue.structural_pending_count",
            new_callable=AsyncMock,
            side_effect=[2, 0],
        ),
        patch("app.index.structural_queue.get_redis") as get_redis,
        patch(
            "app.index.enrichment_queue.ensure_project_enrichment",
            ensure,
        ),
    ):
        redis = AsyncMock()
        redis.exists = AsyncMock(return_value=True)
        get_redis.return_value = redis

        await maybe_schedule_enrichment_after_structural(
            project_id, 1, batch_seq=2, last_batch=True
        )
        ensure.assert_not_awaited()

        await maybe_schedule_enrichment_after_structural(
            project_id, 1, batch_seq=2, last_batch=True
        )
        ensure.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconcile_clears_stale_lock():
    project_id = uuid4()
    project = MagicMock()
    project.id = project_id
    project.index_generation = 1
    project.index_cancelled_at = None
    project.enrichment_stage = "summaries"
    project.enrichment_offset = 20
    project.enrichment_heartbeat_at = datetime.now(UTC) - timedelta(seconds=600)

    redis = AsyncMock()
    redis.exists = AsyncMock(return_value=True)
    redis.delete = AsyncMock()
    redis.set = AsyncMock(return_value=True)
    redis.rpush = AsyncMock()

    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [project]
    session.execute = AsyncMock(return_value=result)

    with (
        patch("app.index.enrichment_queue.get_redis", return_value=redis),
        patch("app.index.enrichment_queue.async_session_factory", return_value=session),
        patch("app.index.enrichment_queue.settings") as mock_settings,
        patch(
            "app.index.enrichment_queue.schedule_project_enrichment", new_callable=AsyncMock
        ) as enqueue,
        patch("app.index.enrichment_queue._clear_dedup", new_callable=AsyncMock) as clear_dedup,
    ):
        mock_settings.enrich_stale_after_sec = 60
        mock_settings.enrich_lock_ttl_sec = 180
        requeued = await reconcile_stale_enrichment()

    assert requeued == 1
    assert any(
        call.args == (_lock_key(project_id),)
        for call in redis.delete.await_args_list
    )
    clear_dedup.assert_awaited_once()
    enqueue.assert_awaited_once()
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconcile_resumes_chunk_embeddings_stage():
    project_id = uuid4()
    project = MagicMock()
    project.id = project_id
    project.index_generation = 2
    project.index_cancelled_at = None
    project.enrichment_stage = "chunk_embeddings"
    project.enrichment_offset = 64
    project.enrichment_heartbeat_at = datetime.now(UTC) - timedelta(seconds=600)

    redis = AsyncMock()
    redis.exists = AsyncMock(return_value=False)
    redis.delete = AsyncMock()
    redis.rpush = AsyncMock()

    session = AsyncMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [project]
    session.execute = AsyncMock(return_value=result)

    with (
        patch("app.index.enrichment_queue.get_redis", return_value=redis),
        patch("app.index.enrichment_queue.async_session_factory", return_value=session),
        patch("app.index.enrichment_queue.settings") as mock_settings,
        patch(
            "app.index.enrichment_queue.schedule_project_enrichment", new_callable=AsyncMock
        ) as enqueue,
        patch("app.index.enrichment_queue._clear_dedup", new_callable=AsyncMock),
    ):
        mock_settings.enrich_stale_after_sec = 60
        requeued = await reconcile_stale_enrichment()

    assert requeued == 1
    enqueue.assert_awaited_once()


def test_compute_enrichment_total_covers_symbols_and_chunks():
    from app.index.enrichment_queue import _compute_enrichment_total

    assert _compute_enrichment_total(need_summary=2, symbol_count=100, chunk_count=50) == 153
    assert _compute_enrichment_total(need_summary=0, symbol_count=0, chunk_count=0) == 1


def test_valid_enrichment_steps_include_chunk_contexts():
    from app.index.enrichment_queue import VALID_STEPS

    assert "chunk_contexts" in VALID_STEPS
    assert VALID_STEPS == frozenset(
        {"summaries", "chunk_contexts", "embeddings", "chunk_embeddings", "graph", "finalize"}
    )
