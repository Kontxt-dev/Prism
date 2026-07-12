from pathlib import Path

import pytest

from app.intelligence.hashing import symbol_id
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.store import IntelligenceStore


@pytest.fixture
def intelligence_repo(tmp_path: Path) -> IntelligenceRepository:
    store = IntelligenceStore(tmp_path / "intel.db")
    return IntelligenceRepository(store)


def test_apply_batch_upserts_symbols(intelligence_repo: IntelligenceRepository):
    project_id = "proj-1"
    intelligence_repo.ensure_project(project_id)

    file_count, symbol_count = intelligence_repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="abc123",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "app/main.py",
                "content_hash": "hash1",
                "language": "python",
                "domain": "api",
            }
        ],
        symbols=[
            {
                "file_path": "app/main.py",
                "kind": "function",
                "name": "main",
                "qualified_name": "main",
                "start_line": 1,
                "end_line": 3,
                "signature": "def main():",
                "signature_hash": "sig1",
            }
        ],
        edges=[],
    )

    assert file_count == 1
    assert symbol_count == 1
    row = intelligence_repo.resolve_symbol_at_line(project_id, "app/main.py", 1)
    assert row is not None
    assert row["name"] == "main"


def test_apply_batch_is_idempotent(intelligence_repo: IntelligenceRepository):
    project_id = "proj-2"
    intelligence_repo.ensure_project(project_id)
    payload = dict(
        project_id=project_id,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[{"path": "a.py", "content_hash": "h", "language": "python"}],
        symbols=[
            {
                "file_path": "a.py",
                "kind": "function",
                "name": "f",
                "qualified_name": "f",
                "start_line": 1,
                "end_line": 1,
                "signature": "def f():",
                "signature_hash": "s",
            }
        ],
        edges=[],
    )
    first = intelligence_repo.apply_batch(**payload)
    second = intelligence_repo.apply_batch(**payload)
    assert first == second


def test_tombstone_delete_path(intelligence_repo: IntelligenceRepository):
    project_id = "proj-3"
    intelligence_repo.ensure_project(project_id)
    intelligence_repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[{"path": "gone.py", "content_hash": "h", "language": "python"}],
        symbols=[
            {
                "file_path": "gone.py",
                "kind": "function",
                "name": "gone",
                "qualified_name": "gone",
                "start_line": 1,
                "end_line": 1,
                "signature": "def gone():",
                "signature_hash": "s",
            }
        ],
        edges=[],
    )
    intelligence_repo.apply_batch(
        project_id=project_id,
        batch_seq=2,
        merkle_root="root2",
        index_generation=2,
        status="ready_structural",
        deleted_paths=["gone.py"],
        deleted_symbol_ids=[],
        renames=[],
        files=[],
        symbols=[],
        edges=[],
    )
    assert intelligence_repo.resolve_symbol_at_line(project_id, "gone.py", 1) is None


def test_search_fts(intelligence_repo: IntelligenceRepository):
    project_id = "proj-4"
    intelligence_repo.ensure_project(project_id)
    sid = symbol_id(project_id, "svc.py", "UserService.login", "sig")
    intelligence_repo.apply_batch(
        project_id=project_id,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[{"path": "svc.py", "content_hash": "h", "language": "python"}],
        symbols=[
            {
                "symbol_id": sid,
                "file_path": "svc.py",
                "kind": "method",
                "name": "login",
                "qualified_name": "UserService.login",
                "start_line": 10,
                "end_line": 20,
                "signature": "def login(self, email: str) -> User:",
                "signature_hash": "sig",
            }
        ],
        edges=[],
    )
    hits = intelligence_repo.search_fts(project_id, "UserService", limit=5)
    assert hits
    assert hits[0]["qualified_name"] == "UserService.login"
