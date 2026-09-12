"""Tests for server-side agent mirror (Zoekt lexical indexing)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.core.enums import ProjectSource
from app.intelligence.agent_mirror import (
    agent_mirror_path,
    delete_agent_mirror,
    finalize_agent_mirror,
    should_mirror_agent_batch,
    sync_agent_mirror_batch,
)
from app.intelligence.zoekt_scope import zoekt_repo_name


@pytest.fixture
def mirror_root(tmp_path, monkeypatch):
    monkeypatch.setattr("app.intelligence.agent_mirror.settings.agent_mirror_root", str(tmp_path))
    return tmp_path


def test_sync_writes_and_deletes_files(mirror_root):
    user_id = "user-1"
    project_id = "proj-1"
    sync_agent_mirror_batch(
        user_id=user_id,
        project_id=project_id,
        file_sources={"src/main.py": "def hello():\n    pass\n"},
        deleted_paths=[],
        display_name="My Project",
    )
    root = agent_mirror_path(user_id, project_id)
    assert (root / "src" / "main.py").read_text(encoding="utf-8") == "def hello():\n    pass\n"
    assert (root / ".prism" / "display-name").read_text(encoding="utf-8").strip() == "My Project"

    sync_agent_mirror_batch(
        user_id=user_id,
        project_id=project_id,
        file_sources={},
        deleted_paths=["src/main.py"],
    )
    assert not (root / "src" / "main.py").exists()


def test_sync_rejects_path_traversal(mirror_root):
    user_id = "user-1"
    project_id = "proj-1"
    sync_agent_mirror_batch(
        user_id=user_id,
        project_id=project_id,
        file_sources={"../escape.py": "bad"},
        deleted_paths=[],
    )
    root = agent_mirror_path(user_id, project_id)
    assert not (mirror_root / "escape.py").exists()
    assert not (root / "escape.py").exists()


def test_finalize_writes_zoekt_metadata_and_git(mirror_root):
    user_id = "user-1"
    project_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    sync_agent_mirror_batch(
        user_id=user_id,
        project_id=project_id,
        file_sources={"app.py": "x = 1\n"},
    )
    root = agent_mirror_path(user_id, project_id)
    with patch("app.intelligence.agent_mirror.persist_zoekt_aliases_cache"):
        finalize_agent_mirror(
            user_id=user_id,
            project_id=project_id,
            display_name="Demo",
        )
    zoekt_name = (root / ".prism" / "zoekt-name").read_text(encoding="utf-8").strip()
    assert zoekt_name == zoekt_repo_name(project_id)
    assert (root / ".git").is_dir()


def test_delete_removes_mirror_tree(mirror_root):
    user_id = "user-1"
    project_id = "proj-1"
    sync_agent_mirror_batch(
        user_id=user_id,
        project_id=project_id,
        file_sources={"a.py": "pass\n"},
    )
    root = agent_mirror_path(user_id, project_id)
    assert root.is_dir()
    delete_agent_mirror(user_id, project_id)
    assert not root.exists()


def test_should_mirror_agent_batch():
    agent_project = SimpleNamespace(source=ProjectSource.AGENT.value)
    manual_project = SimpleNamespace(source=ProjectSource.MANUAL.value)

    assert should_mirror_agent_batch(agent_project, used_server_root_scan=False) is True
    assert should_mirror_agent_batch(agent_project, used_server_root_scan=True) is False
    assert should_mirror_agent_batch(manual_project, used_server_root_scan=False) is False


def test_secret_gate_denied_file_not_mirrored(mirror_root, monkeypatch):
    from app.intelligence import agent_mirror as mod

    def _deny(_path, _content):
        return "deny", None, "high_entropy"

    monkeypatch.setattr(mod, "gate_file_for_index", _deny)
    sync_agent_mirror_batch(
        user_id="u",
        project_id="p",
        file_sources={"secrets.py": "API_KEY=supersecret"},
    )
    root = agent_mirror_path("u", "p")
    assert not (root / "secrets.py").exists()
