from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.tasks import github_tasks
from app.services.github_service import GitHubService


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


@pytest.mark.asyncio
async def test_run_github_index_uses_module_level_project_repository() -> None:
    """Regression: late local imports must not shadow module-level ProjectRepository."""
    project_id = uuid4()
    user_id = uuid4()
    mock_project = type(
        "Project",
        (),
        {
            "root_path": None,
            "remote_head_sha": None,
            "index_status": "indexing_structural",
        },
    )()

    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()

    with patch("app.tasks.github_tasks._wait_for_project", new=AsyncMock(return_value=True)):
        with patch("app.tasks.github_tasks._is_cancelled", new=AsyncMock(return_value=False)):
            with patch("app.tasks.github_tasks.async_session_factory", return_value=mock_session):
                with patch("app.tasks.github_tasks.ProjectRepository") as repo_cls:
                    repo_cls.return_value.get_by_id = AsyncMock(return_value=mock_project)
                    with patch("app.tasks.github_tasks.OAuthConnectionRepository"):
                        with patch("app.tasks.github_tasks.GitHubService") as github_cls:
                            github_cls.return_value.clone_or_pull = AsyncMock(
                                side_effect=RuntimeError("stop after clone")
                            )
                            await github_tasks.run_github_index(
                                project_id, user_id, "owner/repo", "main"
                            )
    repo_cls.assert_called()


@pytest.mark.asyncio
async def test_diff_paths_classifies_changes_deletes_and_renames() -> None:
    service = GitHubService(AsyncMock())
    service._run_git = AsyncMock(
        side_effect=[
            SimpleNamespace(stdout=""),
            SimpleNamespace(
                stdout=(
                    "M\tsrc/changed.py\n"
                    "D\tsrc/deleted.py\n"
                    "R100\tsrc/old.py\tsrc/new.py\n"
                )
            ),
        ]
    )

    changed, deleted, renames = await service.diff_paths(
        repo_path=Path("/repo"), base_sha="base", head_sha="head"
    )

    assert changed == {"src/changed.py", "src/new.py"}
    assert deleted == ["src/deleted.py", "src/old.py"]
    assert renames == [{"from_path": "src/old.py", "to_path": "src/new.py"}]


@pytest.mark.asyncio
async def test_diff_paths_falls_back_to_full_scan_when_base_is_unavailable() -> None:
    service = GitHubService(AsyncMock())
    missing = subprocess.CalledProcessError(128, ["git"])
    service._run_git = AsyncMock(side_effect=[missing, missing])

    changed, deleted, renames = await service.diff_paths(
        repo_path=Path("/repo"), base_sha="missing", head_sha="head"
    )

    assert changed is None
    assert deleted == []
    assert renames == []
