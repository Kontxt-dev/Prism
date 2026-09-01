"""Chunk-context persistence: partial batches, retryable failures, lockfile skips."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.config import settings
from app.intelligence.services import IngestService, _is_context_enrichment_skippable


def _chunk(cid: str) -> dict:
    return {
        "chunk_id": cid,
        "file_path": "app/svc.py",
        "language": "python",
        "start_line": 1,
        "end_line": 9,
        "text": f"def {cid}(): pass",
        "content_hash": "h",
        "context_status": "pending",
    }


def _service(chunks):
    repo = MagicMock()
    repo.list_chunks_for_file_path.return_value = chunks
    return IngestService(repo), repo


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setattr(settings, "contextual_enrichment_enabled", True)
    monkeypatch.setattr(settings, "contextual_enrichment_batch_chunks", 12)
    monkeypatch.setattr(settings, "contextual_enrichment_parallel_files", 1)


async def _run(service, contexts, file_path="app/svc.py"):
    gateway = MagicMock()
    gateway.is_configured.return_value = True
    gateway.generate_chunk_contexts_batch = AsyncMock(return_value=contexts)
    cache = MagicMock()
    cache.get.return_value = "file source"
    with patch("app.intelligence.services.get_llm_gateway", return_value=gateway):
        updated = await service.apply_chunk_contexts_batch(
            project_id=uuid4(), file_paths=[file_path], file_cache=cache
        )
    return updated, gateway


async def test_partial_batch_stores_what_came_back():
    service, repo = _service([_chunk("a"), _chunk("b"), _chunk("c")])
    updated, _ = await _run(service, {"a": "ctx a", "b": "ctx b"})

    assert updated == 2
    stored = repo.update_chunk_context_batch.call_args[0][1]
    assert {row[0] for row in stored} == {"a", "b"}


async def test_undescribed_chunks_are_failed_not_skipped():
    """'skipped' is terminal; these must stay eligible for a later retry."""
    service, repo = _service([_chunk("a"), _chunk("b"), _chunk("c")])
    await _run(service, {"a": "ctx a"})

    assert set(repo.mark_chunk_context_failed.call_args[0][1]) == {"b", "c"}
    repo.mark_chunk_context_skipped.assert_not_called()


async def test_a_wholly_lost_batch_is_retryable():
    service, repo = _service([_chunk("a"), _chunk("b")])
    updated, _ = await _run(service, {})

    assert updated == 0
    repo.update_chunk_context_batch.assert_not_called()
    assert set(repo.mark_chunk_context_failed.call_args[0][1]) == {"a", "b"}
    repo.mark_chunk_context_skipped.assert_not_called()


async def test_a_full_batch_marks_nothing_failed():
    service, repo = _service([_chunk("a"), _chunk("b")])
    updated, _ = await _run(service, {"a": "x", "b": "y"})

    assert updated == 2
    repo.mark_chunk_context_failed.assert_not_called()


async def test_lockfiles_are_skipped_without_an_llm_call():
    service, repo = _service([_chunk("a"), _chunk("b")])
    updated, gateway = await _run(service, {}, file_path="frontend/package-lock.json")

    assert updated == 0
    gateway.generate_chunk_contexts_batch.assert_not_called()
    assert set(repo.mark_chunk_context_skipped.call_args[0][1]) == {"a", "b"}
    repo.mark_chunk_context_failed.assert_not_called()


@pytest.mark.parametrize(
    "path",
    ["package-lock.json", "frontend/pnpm-lock.yaml", "web/yarn.lock", "go.sum"],
)
def test_generated_manifests_are_recognised(path):
    assert _is_context_enrichment_skippable(path)


@pytest.mark.parametrize("path", ["app/svc.py", "docs/yarn.lock.md"])
def test_source_files_are_not_skipped(path):
    assert not _is_context_enrichment_skippable(path)
