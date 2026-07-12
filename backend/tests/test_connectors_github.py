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
        yield db_session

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
        "app.api.routes.connectors.run_github_index",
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
async def test_create_github_project_commits_before_scheduling_index(
    github_client: tuple[AsyncClient, MagicMock],
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _mock_github = github_client
    commit_spy = AsyncMock(wraps=db_session.commit)
    db_session.commit = commit_spy
    run_index = AsyncMock()
    monkeypatch.setattr("app.api.routes.connectors.run_github_index", run_index)

    _, token, _, _ = await register_user(client)
    created = await client.post(
        "/api/v1/connectors/github/projects",
        headers=auth_headers(token),
        json={"repo_full_name": "owner/test-repo", "name": "test-repo"},
    )

    assert created.status_code == 201, created.text
    commit_spy.assert_awaited()
