from __future__ import annotations

from uuid import UUID, uuid4

from app.intelligence.reconcile import IndexReconcileService
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.services import ScanService


def test_build_payload_from_contents_parses_symbols():
    project_id = uuid4()
    payload = ScanService().build_payload_from_contents(
        project_id=project_id,
        entries=[
            {
                "path": "main.py",
                "content_hash": "abc",
                "language": "python",
                "content": "def hello():\n    return 1\n",
            }
        ],
        provenance="local",
    )
    assert len(payload["files"]) == 1
    assert payload["files"][0]["source_stream"] == "local"
    assert payload["files"][0]["local_hash"] == "abc"
    assert len(payload["symbols"]) >= 1
    assert any(s["name"] == "hello" for s in payload["symbols"])


def test_reconcile_counts_local_ahead(tmp_path):
    from app.intelligence.store import IntelligenceStore

    store = IntelligenceStore(tmp_path / "intel.db")
    repo = IntelligenceRepository(store)
    pid = str(uuid4())
    repo.ensure_project(pid)
    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "a.py",
                "content_hash": "remote1",
                "source_stream": "remote",
                "remote_hash": "remote1",
            },
            {
                "path": "b.py",
                "content_hash": "same",
                "source_stream": "local",
                "remote_hash": "same",
                "local_hash": "same",
            },
            {
                "path": "c.py",
                "content_hash": "local2",
                "source_stream": "local",
                "remote_hash": "remote2",
                "local_hash": "local2",
            },
        ],
        symbols=[],
        edges=[],
    )
    count = IndexReconcileService(repo).count_local_ahead(UUID(pid))
    assert count == 1


def test_clear_local_override_restores_remote_provenance(tmp_path):
    from app.intelligence.store import IntelligenceStore

    store = IntelligenceStore(tmp_path / "intel.db")
    repo = IntelligenceRepository(store)
    pid = str(uuid4())
    repo.ensure_project(pid)
    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="root",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "a.py",
                "content_hash": "local",
                "source_stream": "local",
                "remote_hash": "remote",
                "local_hash": "local",
            }
        ],
        symbols=[],
        edges=[],
    )

    repo.clear_local_overrides(pid, ["a.py"])

    provenance = repo.list_file_provenance(pid)
    assert provenance == [
        {
            "path": "a.py",
            "content_hash": "remote",
            "source_stream": "remote",
            "remote_hash": "remote",
            "local_hash": None,
        }
    ]
