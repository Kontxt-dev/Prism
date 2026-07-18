from __future__ import annotations

import hashlib
import hmac
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.core.enums import IndexJobStatus, IndexJobType
from app.db.models.index_job import IndexJob
from app.index import scan_queue
from app.services.github_webhook import GitHubWebhookHandler
from app.tasks import github_tasks


@pytest.mark.asyncio
async def test_schedule_github_index_enqueues(monkeypatch: pytest.MonkeyPatch) -> None:
    enqueued = AsyncMock(return_value=uuid4())
    monkeypatch.setattr(github_tasks, "enqueue_github_index", enqueued)
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)

    project_id = uuid4()
    user_id = uuid4()
    await github_tasks.schedule_github_index(project_id, user_id, "owner/repo", "main")
    enqueued.assert_awaited_once_with(
        project_id=project_id,
        user_id=user_id,
        repo_full_name="owner/repo",
        branch="main",
        force=False,
        target_sha=None,
    )


@pytest.mark.asyncio
async def test_spawn_github_index_enqueues_on_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    started = asyncio.Event()

    async def fake_enqueue(**_kwargs):
        started.set()
        return uuid4()

    monkeypatch.setattr(github_tasks, "enqueue_github_index", fake_enqueue)
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)

    github_tasks.spawn_github_index(uuid4(), uuid4(), "owner/repo", "main")
    await asyncio.wait_for(started.wait(), timeout=2.0)


@pytest.mark.asyncio
async def test_run_github_index_skips_unchanged_sha() -> None:
    project_id = uuid4()
    user_id = uuid4()
    sha = "abc123def456"

    mock_project = MagicMock()
    mock_project.root_path = "/tmp/repo"
    mock_project.remote_head_sha = sha
    mock_project.symbol_count = 10
    mock_project.file_count = 5
    mock_project.index_status = "ready_semantic"
    mock_project.index_error = None

    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()

    github = MagicMock()
    github.resolve_remote_head = AsyncMock(return_value=sha)
    github.clone_or_pull = AsyncMock()

    skipped = AsyncMock()

    with patch("app.tasks.github_tasks._wait_for_project", new=AsyncMock(return_value=True)):
        with patch("app.tasks.github_tasks._is_cancelled", new=AsyncMock(return_value=False)):
            with patch("app.tasks.github_tasks.async_session_factory", return_value=mock_session):
                with patch("app.tasks.github_tasks.ProjectRepository") as repo_cls:
                    repo_cls.return_value.get_by_id = AsyncMock(return_value=mock_project)
                    with patch("app.tasks.github_tasks.OAuthConnectionRepository"):
                        with patch("app.tasks.github_tasks.GitHubService", return_value=github):
                            with patch("app.tasks.github_tasks.mark_job_skipped", skipped):
                                outcome = await github_tasks.run_github_index(
                                    project_id,
                                    user_id,
                                    "owner/repo",
                                    "main",
                                    force=False,
                                    job_id=uuid4(),
                                )

    assert outcome == "skipped"
    github.clone_or_pull.assert_not_awaited()
    skipped.assert_awaited()


@pytest.mark.asyncio
async def test_run_github_index_force_bypasses_delta() -> None:
    project_id = uuid4()
    user_id = uuid4()
    sha = "abc123def456"

    mock_project = MagicMock()
    mock_project.root_path = None
    mock_project.remote_head_sha = sha
    mock_project.symbol_count = 10
    mock_project.file_count = 5
    mock_project.index_status = "indexing_structural"
    mock_project.index_error = None

    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()

    github = MagicMock()
    github.resolve_remote_head = AsyncMock(return_value=sha)
    github.clone_or_pull = AsyncMock(side_effect=RuntimeError("stop after clone"))

    with patch("app.tasks.github_tasks._wait_for_project", new=AsyncMock(return_value=True)):
        with patch("app.tasks.github_tasks._is_cancelled", new=AsyncMock(return_value=False)):
            with patch("app.tasks.github_tasks.async_session_factory", return_value=mock_session):
                with patch("app.tasks.github_tasks.ProjectRepository") as repo_cls:
                    repo_cls.return_value.get_by_id = AsyncMock(return_value=mock_project)
                    with patch("app.tasks.github_tasks.OAuthConnectionRepository"):
                        with patch("app.tasks.github_tasks.GitHubService", return_value=github):
                            outcome = await github_tasks.run_github_index(
                                project_id,
                                user_id,
                                "owner/repo",
                                "main",
                                force=True,
                            )

    assert outcome == "failed"
    github.clone_or_pull.assert_awaited_once()


@pytest.mark.asyncio
async def test_github_webhook_verifies_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "github_webhook_secret", "test-secret")
    body = b'{"ref":"refs/heads/main"}'
    digest = hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()
    handler = GitHubWebhookHandler(AsyncMock())
    assert handler.verify_signature(body, signature=f"sha256={digest}") is True
    assert handler.verify_signature(body, signature="sha256=deadbeef") is False
    monkeypatch.setattr(settings, "github_webhook_secret", None)
    assert handler.verify_signature(body, signature=f"sha256={digest}") is False


@pytest.mark.asyncio
async def test_github_webhook_enqueues_on_push(monkeypatch: pytest.MonkeyPatch) -> None:
    project = MagicMock()
    project.id = uuid4()
    project.user_id = uuid4()
    project.github_default_branch = "main"
    project.remote_head_sha = "oldsha"

    session = AsyncMock()
    handler = GitHubWebhookHandler(session)
    handler._projects.list_by_github_repo = AsyncMock(return_value=[project])
    schedule = AsyncMock()
    monkeypatch.setattr("app.services.github_webhook.schedule_github_index", schedule)

    result = await handler.handle_event(
        "push",
        {
            "ref": "refs/heads/main",
            "after": "newsha",
            "deleted": False,
            "repository": {"full_name": "owner/repo"},
        },
    )
    assert result["enqueued"] == 1
    schedule.assert_awaited_once()


@pytest.mark.asyncio
async def test_github_webhook_skips_unchanged_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    sha = "same-sha"
    project = MagicMock()
    project.id = uuid4()
    project.user_id = uuid4()
    project.github_default_branch = "main"
    project.remote_head_sha = sha

    session = AsyncMock()
    handler = GitHubWebhookHandler(session)
    handler._projects.list_by_github_repo = AsyncMock(return_value=[project])
    schedule = AsyncMock()
    monkeypatch.setattr("app.services.github_webhook.schedule_github_index", schedule)

    result = await handler.handle_event(
        "push",
        {
            "ref": "refs/heads/main",
            "after": sha,
            "deleted": False,
            "repository": {"full_name": "owner/repo"},
        },
    )
    assert result["enqueued"] == 0
    assert result["skipped"] == 1
    schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_enqueue_dedupes_active_job(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)
    redis = AsyncMock()
    redis.xadd = AsyncMock()
    redis.xgroup_create = AsyncMock()
    monkeypatch.setattr(scan_queue, "get_redis", lambda: redis)

    project_id = uuid4()
    user_id = uuid4()
    active = IndexJob(
        id=uuid4(),
        project_id=project_id,
        job_type=IndexJobType.GITHUB_INDEX.value,
        status=IndexJobStatus.QUEUED.value,
        payload_json="{}",
    )

    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()

    with patch("app.index.scan_queue.async_session_factory", return_value=mock_session):
        with patch("app.index.scan_queue.IndexJobRepository") as repo_cls:
            repo_cls.return_value.get_active = AsyncMock(return_value=active)
            repo_cls.return_value.create_job = AsyncMock()
            job_id = await scan_queue.enqueue_github_index(
                project_id=project_id,
                user_id=user_id,
                repo_full_name="owner/repo",
                branch="main",
                force=False,
            )

    assert job_id == active.id
    repo_cls.return_value.create_job.assert_not_awaited()
    redis.rpush.assert_not_awaited()


@pytest.mark.asyncio
async def test_recover_stuck_scan_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    job = MagicMock()
    job.id = uuid4()
    job.project_id = uuid4()
    job.job_type = IndexJobType.GITHUB_INDEX.value
    job.payload_json = (
        '{"project_id":"%s","user_id":"%s","repo_full_name":"o/r","branch":"main"}'
        % (job.project_id, uuid4())
    )

    redis = AsyncMock()
    redis.rpush = AsyncMock()
    monkeypatch.setattr(scan_queue, "get_redis", lambda: redis)

    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()

    with patch("app.index.scan_queue.async_session_factory", return_value=mock_session):
        with patch("app.index.scan_queue.IndexJobRepository") as repo_cls:
            repo_cls.return_value.list_expired_leases = AsyncMock(return_value=[job])
            repo_cls.return_value.requeue_expired = AsyncMock()
            recovered = await scan_queue.recover_stuck_scan_jobs()

    assert recovered == 1
    redis.xadd.assert_awaited_once()
