"""grep_files: pure rendering (grep_search) and the index-based search itself."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.intelligence.grep_search import GrepResult, build_grep
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import QueryService
from app.intelligence.store import IntelligenceStore


def test_build_grep_renders_matches_grouped_by_file():
    result = build_grep(
        [
            {"path": "app/main.py", "line": 10, "text": "def handleLogin():"},
            {"path": "app/auth.py", "line": 3, "text": "def handleLogin(request):"},
        ],
        pattern="handleLogin",
    )
    rendered = result.render()
    assert "2 match(es) for 'handleLogin'" in rendered
    assert "app/main.py:" in rendered
    assert "    10| def handleLogin():" in rendered
    assert "not citable" in rendered


def test_build_grep_empty():
    result = build_grep([], pattern="doesNotExist")
    assert result.kind == "empty"
    assert "No matches for 'doesNotExist'" in result.render()


def test_grep_result_invalid_pattern_renders_error():
    result = GrepResult(kind="invalid_pattern", pattern="(unclosed", error="missing ), unterminated subpattern")
    rendered = result.render()
    assert "not a valid regular expression" in rendered
    assert "missing )" in rendered


@pytest.fixture
def query_service(tmp_path: Path) -> QueryService:
    store = IntelligenceStore(tmp_path / "intel.db")
    repo = IntelligenceRepository(store)
    project_id = "proj-grep"
    repo.ensure_project(project_id)
    repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {"path": "app/main.py", "content_hash": "h1", "language": "python"},
            {"path": "app/auth.py", "content_hash": "h2", "language": "python"},
        ],
        symbols=[],
        edges=[],
        chunks=[
            {
                "file_path": "app/main.py",
                "content_hash": "h1",
                "kind": "symbol_body",
                "start_line": 1,
                "end_line": 3,
                "text": "def handleLogin():\n    pass\n",
            },
            {
                "file_path": "app/auth.py",
                "content_hash": "h2",
                "kind": "symbol_body",
                "start_line": 10,
                "end_line": 12,
                "text": "class Auth:\n    def other(self):\n        pass",
            },
        ],
    )
    return QueryService(repo)


def test_grep_project_files_finds_matches_with_absolute_line_numbers(query_service):
    result = query_service.grep_project_files("proj-grep", pattern="handleLogin")
    assert result.kind == "matches"
    assert result.total_matches == 1
    assert result.matches[0].path == "app/main.py"
    assert result.matches[0].line == 1


def test_grep_project_files_case_insensitive(query_service):
    result = query_service.grep_project_files(
        "proj-grep", pattern="HANDLELOGIN", case_sensitive=False
    )
    assert result.total_matches == 1

    sensitive = query_service.grep_project_files(
        "proj-grep", pattern="HANDLELOGIN", case_sensitive=True
    )
    assert sensitive.kind == "empty"


def test_grep_project_files_scopes_by_path(query_service):
    result = query_service.grep_project_files("proj-grep", pattern="def ", path="app/auth.py")
    assert result.total_matches == 1
    assert result.matches[0].path == "app/auth.py"


def test_grep_project_files_invalid_pattern(query_service):
    result = query_service.grep_project_files("proj-grep", pattern="(unclosed")
    assert result.kind == "invalid_pattern"
    assert result.error
