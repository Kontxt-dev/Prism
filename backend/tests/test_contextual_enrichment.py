"""Contextual chunk enrichment tests."""

from __future__ import annotations

from uuid import uuid4

from app.intelligence.contextual_chunk import FileContentCache, chunk_embed_document


def test_chunk_embed_document_includes_model_context():
    doc = chunk_embed_document(
        {
            "file_path": "app/temporal/instagram/workflow.py",
            "language": "python",
            "start_line": 280,
            "end_line": 288,
            "text": "await workflow.execute_activity(create_semantic_view_activity",
            "model_context": "Instagram historical sync rebuilds semantic view after Snowflake load.",
        }
    )
    assert "File: app/temporal/instagram/workflow.py" in doc
    assert "Instagram historical sync" in doc
    assert "create_semantic_view_activity" in doc


def test_file_content_cache_reads_once(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "app" / "svc.py"
    path.parent.mkdir(parents=True)
    path.write_text("def foo(): pass\n", encoding="utf-8")
    cache = FileContentCache()
    chunks = [{"text": "def foo(): pass", "start_line": 1}]
    first = cache.get(
        project_id="p1",
        file_path="app/svc.py",
        content_hash="abc",
        root_path=str(root),
        chunks=chunks,
        max_chars=8000,
    )
    path.write_text("CHANGED\n", encoding="utf-8")
    second = cache.get(
        project_id="p1",
        file_path="app/svc.py",
        content_hash="abc",
        root_path=str(root),
        chunks=chunks,
        max_chars=8000,
    )
    assert first == second
    assert "def foo" in first


def test_valid_enrichment_steps_include_chunk_contexts():
    from app.index.enrichment_queue import VALID_STEPS

    assert "chunk_contexts" in VALID_STEPS
    assert VALID_STEPS == frozenset(
        {"summaries", "chunk_contexts", "embeddings", "chunk_embeddings", "graph", "finalize"}
    )


def test_reset_chunk_contexts_for_files(tmp_path):
    from app.intelligence.repository import IntelligenceRepository
    from app.intelligence.store import IntelligenceStore

    repo = IntelligenceRepository(IntelligenceStore(tmp_path / "intel.db"))
    pid = str(uuid4())
    with repo._store.connection() as conn:
        for cid, path in (("c1", "a.py"), ("c2", "b.py")):
            conn.execute(
                """
                INSERT INTO code_chunks (
                    chunk_id, project_id, file_path, symbol_id, chunk_index, kind,
                    language, source_stream, start_line, end_line, content_hash, text,
                    status, vector_status, context_status, index_generation, last_seen_at
                ) VALUES (?, ?, ?, NULL, 0, 'symbol_body', 'python', 'default',
                          1, 2, 'hash1', 'def foo(): pass', 'active', 'ready', 'ready', 1,
                          datetime('now'))
                """,
                (cid, pid, path),
            )
            conn.execute(
                "UPDATE code_chunks SET model_context = 'done' WHERE project_id = ? AND chunk_id = ?",
                (pid, cid),
            )
    n = repo.reset_chunk_contexts_for_files(pid, ["a.py"])
    assert n == 1
    assert repo.get_chunk(pid, "c1")["context_status"] == "pending"
    assert repo.get_chunk(pid, "c2")["context_status"] == "ready"


def test_reset_chunk_contexts_for_reenrich(tmp_path):
    from app.intelligence.repository import IntelligenceRepository
    from app.intelligence.store import IntelligenceStore

    repo = IntelligenceRepository(IntelligenceStore(tmp_path / "intel.db"))
    pid = str(uuid4())
    with repo._store.connection() as conn:
        conn.execute(
            """
            INSERT INTO code_chunks (
                chunk_id, project_id, file_path, symbol_id, chunk_index, kind,
                language, source_stream, start_line, end_line, content_hash, text,
                status, vector_status, context_status, index_generation, last_seen_at
            ) VALUES (?, ?, ?, NULL, 0, 'symbol_body', 'python', 'default',
                      1, 2, 'hash1', 'def foo(): pass', 'active', 'ready', 'ready', 1, datetime('now'))
            """,
            ("c1", pid, "svc.py"),
        )
        conn.execute(
            "UPDATE code_chunks SET model_context = 'done' WHERE project_id = ? AND chunk_id = 'c1'",
            (pid,),
        )
    n = repo.reset_chunk_contexts_for_reenrich(pid)
    assert n == 1
    row = repo.get_chunk(pid, "c1")
    assert row is not None
    assert row.get("context_status") == "pending"
    assert row.get("model_context") is None
    assert row.get("vector_status") == "pending"
