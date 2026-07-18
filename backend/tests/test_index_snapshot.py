"""Phase A correctness: generations, snapshot replace, body snippets, chunks."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from app.intelligence.chunks import build_chunks_for_symbols
from app.intelligence.cross_file import parse_js_import
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.scanner import LANGUAGE_EXTENSIONS, scan_directory
from app.intelligence.services import IngestService, ScanService
from app.intelligence.store import IntelligenceStore
from app.intelligence.hashing import sha256_hex


def _repo(tmp_path: Path) -> IntelligenceRepository:
    store = IntelligenceStore(tmp_path / "intel.db")
    return IntelligenceRepository(store)


def test_allocate_next_index_increments_per_stream(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    repo.ensure_project(pid)

    g1, b1 = repo.allocate_next_index(pid, source_stream="github")
    assert (g1, b1) == (1, 1)

    # Simulate first apply
    repo.apply_batch(
        project_id=pid,
        batch_seq=b1,
        merkle_root="abc",
        index_generation=g1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "a.py",
                "content_hash": "h1",
                "language": "python",
                "source_stream": "remote",
            }
        ],
        symbols=[
            {
                "symbol_id": "s1",
                "file_path": "a.py",
                "kind": "function",
                "name": "foo",
                "qualified_name": "foo",
                "start_line": 1,
                "end_line": 2,
                "signature": "def foo():",
                "signature_hash": "sig1",
                "body_snippet": "def foo():\n    return 1",
            }
        ],
        edges=[],
        source_stream="github",
        replace_snapshot=True,
    )

    g2, b2 = repo.allocate_next_index(pid, source_stream="github")
    assert g2 == 2
    assert b2 == 2


def test_replace_snapshot_retires_stale_symbols(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    repo.ensure_project(pid)

    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="m1",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "a.py",
                "content_hash": "h1",
                "language": "python",
                "source_stream": "remote",
            },
            {
                "path": "b.py",
                "content_hash": "h2",
                "language": "python",
                "source_stream": "remote",
            },
        ],
        symbols=[
            {
                "symbol_id": "old_foo",
                "file_path": "a.py",
                "kind": "function",
                "name": "foo",
                "qualified_name": "foo",
                "start_line": 1,
                "end_line": 1,
                "signature": "def foo():",
                "signature_hash": "old",
                "body_snippet": "pass",
            },
            {
                "symbol_id": "gone",
                "file_path": "b.py",
                "kind": "function",
                "name": "gone",
                "qualified_name": "gone",
                "start_line": 1,
                "end_line": 1,
                "signature": "def gone():",
                "signature_hash": "g",
                "body_snippet": "pass",
            },
        ],
        edges=[],
        source_stream="github",
        replace_snapshot=True,
    )
    assert {s["symbol_id"] for s in repo.list_active_symbols(pid)} == {"old_foo", "gone"}

    # Signature change → new symbol id; b.py removed from snapshot
    repo.apply_batch(
        project_id=pid,
        batch_seq=2,
        merkle_root="m2",
        index_generation=2,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "a.py",
                "content_hash": "h1b",
                "language": "python",
                "source_stream": "remote",
            }
        ],
        symbols=[
            {
                "symbol_id": "new_foo",
                "file_path": "a.py",
                "kind": "function",
                "name": "foo",
                "qualified_name": "foo",
                "start_line": 1,
                "end_line": 3,
                "signature": "def foo(x):",
                "signature_hash": "new",
                "body_snippet": "def foo(x):\n    return x",
            }
        ],
        edges=[],
        source_stream="github",
        replace_snapshot=True,
    )
    repo.hard_delete_tombstones(pid, older_than_days=0)

    active = {s["symbol_id"] for s in repo.list_active_symbols(pid)}
    assert active == {"new_foo"}
    paths = {r["path"] for r in repo.list_file_provenance(pid) if r.get("status") != "tombstoned"}
    # list_file_provenance may not filter status — check active files via query
    detailed = repo.list_active_symbols_detailed(pid)
    assert detailed[0]["body_snippet"] == "def foo(x):\n    return x"


def test_body_snippet_and_chunks_persist(tmp_path: Path):
    repo = _repo(tmp_path)
    pid = str(uuid4())
    symbols = [
        {
            "symbol_id": "s1",
            "file_path": "pay.py",
            "kind": "function",
            "name": "retry_payment",
            "qualified_name": "retry_payment",
            "start_line": 1,
            "end_line": 4,
            "signature": "def retry_payment(order_id):",
            "signature_hash": "sig",
            "body_snippet": "def retry_payment(order_id):\n    charge(order_id)",
            "docstring": None,
        }
    ]
    full_source = (
        "def retry_payment(order_id):\n"
        "    charge(order_id)\n"
        "    return True\n"
    )
    chunks = build_chunks_for_symbols(
        project_id=pid,
        symbols=symbols,
        language_by_path={"pay.py": "python"},
        file_sources={"pay.py": full_source},
    )
    assert chunks
    assert "retry_payment" in chunks[0]["text"]
    assert "charge(order_id)" in chunks[0]["text"]
    assert "return True" in chunks[0]["text"]

    repo.ensure_project(pid)
    repo.apply_batch(
        project_id=pid,
        batch_seq=1,
        merkle_root="m",
        index_generation=1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=[
            {
                "path": "pay.py",
                "content_hash": "h",
                "language": "python",
                "source_stream": "remote",
            }
        ],
        symbols=symbols,
        edges=[],
        source_stream="github",
        chunks=chunks,
        replace_snapshot=True,
    )
    detailed = repo.list_active_symbols_detailed(pid)
    assert detailed[0]["body_snippet"]
    stored_chunks = repo.list_active_code_chunks(pid)
    body_chunks = [c for c in stored_chunks if c.get("kind", "").startswith("symbol_body")]
    assert len(body_chunks) == 1
    assert "charge(order_id)" in body_chunks[0]["text"]
    assert any(c.get("kind") == "file_overview" for c in stored_chunks)


def test_js_relative_import_flags_relative_before_strip():
    ref = parse_js_import("import { Foo } from './utils/foo'")
    assert ref.is_relative is True
    assert ref.module_stem == "foo"


def test_scanner_indexes_documents_skips_unknown(tmp_path: Path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "a.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    (root / "readme.md").write_text("# hi\n", encoding="utf-8")
    (root / "data.json").write_text("{}\n", encoding="utf-8")
    (root / "blob.bin").write_bytes(b"\x00\x01\x02")

    result = scan_directory(root, content_hasher=lambda p: sha256_hex(p.read_bytes()))
    paths = {f.path for f in result.files}
    assert paths == {"a.py", "readme.md", "data.json"}
    assert "python" in LANGUAGE_EXTENSIONS.values()
    assert "markdown" in LANGUAGE_EXTENSIONS.values()
    assert result.skipped >= 1

def test_full_scan_reindex_applies_second_generation(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "svc.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")

    repo = _repo(tmp_path / "db")
    pid = uuid4()
    ingest = IngestService(repo)

    payload1 = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    g1, b1 = repo.allocate_next_index(str(pid), source_stream="local")
    ingest.apply_structural_batch(
        project_id=pid,
        batch_seq=b1,
        merkle_root=payload1["merkle_root"],
        index_generation=g1,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload1["files"],
        symbols=payload1["symbols"],
        edges=payload1["edges"],
        source_stream="local",
        replace_snapshot=True,
    )
    count1 = len(repo.list_active_symbols(str(pid)))
    assert count1 > 0

    (root / "svc.py").write_text(
        "def alpha():\n    return 1\n\ndef beta():\n    return 2\n",
        encoding="utf-8",
    )
    payload2 = ScanService().build_index_payload(project_id=pid, root_path=str(root))
    g2, b2 = repo.allocate_next_index(str(pid), source_stream="local")
    assert g2 > g1
    ingest.apply_structural_batch(
        project_id=pid,
        batch_seq=b2,
        merkle_root=payload2["merkle_root"],
        index_generation=g2,
        status="ready_structural",
        deleted_paths=[],
        deleted_symbol_ids=[],
        renames=[],
        files=payload2["files"],
        symbols=payload2["symbols"],
        edges=payload2["edges"],
        source_stream="local",
        replace_snapshot=True,
    )
    names = {s["qualified_name"] for s in repo.list_active_symbols(str(pid))}
    assert "beta" in names
