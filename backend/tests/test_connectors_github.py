from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_db
from app.api.intelligence_dependencies import get_github_service
from app.infrastructure.redis_client import close_redis, init_redis
from app.intelligence.dependencies import init_intelligence_store
from app.main import create_app
from app.services.github_service import GitHubService
from tests.conftest import auth_headers, register_user

REPO_META = {
    "id": 42,
    "full_name": "owner/test-repo",
    "name": "test-repo",
    "owner": "owner",
    "private": False,
    "default_branch": "main",
    "html_url": "https://github.com/owner/test-repo",
    "clone_url": "https://github.com/owner/test-repo.git",
}


@pytest.fixture
async def github_client(
    db_session: AsyncSession,
    tmp_path: Path,
) -> AsyncGenerator[tuple[AsyncClient, MagicMock], None]:
    intelligence_db = tmp_path / "intelligence.db"
    os.environ["INTELLIGENCE_DB_PATH"] = str(intelligence_db)
    os.environ["QDRANT_ENABLED"] = "false"
    init_intelligence_store(intelligence_db)

    mock_github = MagicMock(spec=GitHubService)
    mock_github.ensure_unique_repo = AsyncMock()
    mock_github.list_repos = AsyncMock(return_value=[REPO_META])
    mock_github.clone_path = MagicMock(return_value=tmp_path / "github-clones" / "project")

    app = create_app(testing=True)

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        try:
            yield db_session
            await db_session.commit()
        except Exception:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_github_service] = lambda: mock_github

    await init_redis()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, mock_github

    app.dependency_overrides.clear()
    await close_redis()


@pytest.mark.asyncio
async def test_create_github_project_returns_201_with_timestamps(
    github_client: tuple[AsyncClient, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _mock_github = github_client
    monkeypatch.setattr(
        "app.api.routes.connectors.schedule_github_index",
        AsyncMock(),
    )

    _, token, _, _ = await register_user(client)
    created = await client.post(
        "/api/v1/connectors/github/projects",
        headers=auth_headers(token),
        json={"repo_full_name": "owner/test-repo", "name": "test-repo"},
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["github_repo_full_name"] == "owner/test-repo"
    assert body["index_mode"] == "github_only"
    assert body["index_status"] == "indexing_structural"
    assert body["created_at"]
    assert body["updated_at"]


@pytest.mark.asyncio
async def test_create_github_project_schedules_index_task(
    github_client: tuple[AsyncClient, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _mock_github = github_client
    schedule_index = AsyncMock()
    monkeypatch.setattr("app.api.routes.connectors.schedule_github_index", schedule_index)

    _, token, _, _ = await register_user(client)
    created = await client.post(
        "/api/v1/connectors/github/projects",
        headers=auth_headers(token),
        json={"repo_full_name": "owner/test-repo", "name": "test-repo"},
    )

    assert created.status_code == 201, created.text
    schedule_index.assert_awaited_once()
    args = schedule_index.await_args.args
    assert args[1]  # user_id
    assert args[2] == "owner/test-repo"
    assert args[3] == "main"


@pytest.mark.asyncio
async def test_create_github_project_commits_before_index_schedule(
    github_client: tuple[AsyncClient, MagicMock],
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: index must not start against an uncommitted project row."""
    client, _mock_github = github_client
    commit_before_schedule = {"ok": False}
    original_commit = db_session.commit

    async def tracking_commit():
        commit_before_schedule["ok"] = True
        await original_commit()

    schedule_index = AsyncMock()

    async def schedule_after_commit(*args, **kwargs):
        assert commit_before_schedule["ok"], "schedule_github_index ran before session.commit"
        return await schedule_index(*args, **kwargs)

    monkeypatch.setattr(db_session, "commit", tracking_commit)
    monkeypatch.setattr(
        "app.api.routes.connectors.schedule_github_index",
        schedule_after_commit,
    )

    _, token, _, _ = await register_user(client)
    created = await client.post(
        "/api/v1/connectors/github/projects",
        headers=auth_headers(token),
        json={"repo_full_name": "owner/test-repo", "name": "test-repo"},
    )

    assert created.status_code == 201, created.text
    schedule_index.assert_awaited_once()


@pytest.mark.asyncio
async def test_schedule_github_index_awaits_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uuid import uuid4

    from app.tasks import github_tasks

    enqueue = AsyncMock()
    monkeypatch.setattr(github_tasks, "enqueue_github_index", enqueue)
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)

    project_id = uuid4()
    user_id = uuid4()
    await github_tasks.schedule_github_index(project_id, user_id, "owner/repo", "main")
    enqueue.assert_awaited_once_with(
        project_id=project_id,
        user_id=user_id,
        repo_full_name="owner/repo",
        branch="main",
        force=False,
        target_sha=None,
    )


@pytest.mark.asyncio
async def test_spawn_github_index_uses_running_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from uuid import uuid4

    from app.tasks import github_tasks

    started = asyncio.Event()

    async def fake_enqueue(**_kwargs):
        started.set()
        return uuid4()

    monkeypatch.setattr(github_tasks, "enqueue_github_index", fake_enqueue)
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)

    github_tasks.spawn_github_index(uuid4(), uuid4(), "owner/repo", "main")
    await asyncio.wait_for(started.wait(), timeout=2.0)


@pytest.mark.asyncio
async def test_spawn_github_index_no_loop_logs_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    from app.tasks import github_tasks

    errors: list[str] = []

    def capture_error(event, **kwargs):
        errors.append(event)

    monkeypatch.setattr(github_tasks.logger, "error", capture_error)
    monkeypatch.delenv("PRISM_DISABLE_BACKGROUND_SCAN", raising=False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            github_tasks.spawn_github_index,
            uuid4(),
            uuid4(),
            "owner/repo",
            "main",
        )
        future.result(timeout=5)

    assert "github.index_spawn_no_loop" in errors
