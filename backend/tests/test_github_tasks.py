from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.tasks import github_tasks


@pytest.mark.asyncio
async def test_wait_for_project_returns_true_when_project_exists() -> None:
    project_id = uuid4()
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None

    with patch("app.tasks.github_tasks.async_session_factory", return_value=mock_session):
        with patch("app.tasks.github_tasks.ProjectRepository") as repo_cls:
            repo_cls.return_value.get_by_id = AsyncMock(return_value=object())
            found = await github_tasks._wait_for_project(project_id)

    assert found is True
    repo_cls.return_value.get_by_id.assert_awaited_once_with(project_id)


@pytest.mark.asyncio
async def test_wait_for_project_retries_before_giving_up() -> None:
    project_id = uuid4()
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None

    with patch("app.tasks.github_tasks.async_session_factory", return_value=mock_session):
        with patch("app.tasks.github_tasks.ProjectRepository") as repo_cls:
            repo_cls.return_value.get_by_id = AsyncMock(return_value=None)
            with patch("app.tasks.github_tasks.asyncio.sleep", new=AsyncMock()):
                found = await github_tasks._wait_for_project(project_id)

    assert found is False
    assert repo_cls.return_value.get_by_id.await_count == github_tasks._PROJECT_LOOKUP_ATTEMPTS
