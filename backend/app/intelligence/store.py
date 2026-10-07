from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.intelligence.schema import INTELLIGENCE_SCHEMA


class IntelligenceStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        # One reusable read connection per thread. Opening a fresh connection
        # per query costs ~0.25ms (plus schema re-parse), and the retrieval
        # path issues thousands of point reads per request.
        self._local = threading.local()
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _read_conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(INTELLIGENCE_SCHEMA)
            self._migrate(conn)
            conn.commit()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Apply additive migrations for existing databases."""
        cols = {row[1] for row in conn.execute("PRAGMA table_info(symbols)").fetchall()}
        if "community_id" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN community_id INTEGER")
        project_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(project_index)").fetchall()
        }
        if "published_manifest_id" not in project_cols:
            conn.execute("ALTER TABLE project_index ADD COLUMN published_manifest_id TEXT")
        if "body_snippet" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN body_snippet TEXT")
        if "embed_text_hash" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN embed_text_hash TEXT")
        if "vector_status" not in cols:
            conn.execute(
                "ALTER TABLE symbols ADD COLUMN vector_status TEXT NOT NULL DEFAULT 'ready'"
            )
        if "summary_status" not in cols:
            conn.execute(
                "ALTER TABLE symbols ADD COLUMN summary_status TEXT NOT NULL DEFAULT 'ready'"
            )
        edge_cols = {row[1] for row in conn.execute("PRAGMA table_info(symbol_edges)").fetchall()}
        if "confidence_label" not in edge_cols:
            conn.execute(
                "ALTER TABLE symbol_edges ADD COLUMN confidence_label TEXT NOT NULL DEFAULT 'extracted'"
            )
        file_cols = {row[1] for row in conn.execute("PRAGMA table_info(files)").fetchall()}
        if "source_stream" not in file_cols:
            conn.execute("ALTER TABLE files ADD COLUMN source_stream TEXT NOT NULL DEFAULT 'remote'")
        if "remote_hash" not in file_cols:
            conn.execute("ALTER TABLE files ADD COLUMN remote_hash TEXT")
        if "local_hash" not in file_cols:
            conn.execute("ALTER TABLE files ADD COLUMN local_hash TEXT")
        if "file_class" not in file_cols:
            conn.execute(
                "ALTER TABLE files ADD COLUMN file_class TEXT NOT NULL DEFAULT 'production'"
            )
        cols = {row[1] for row in conn.execute("PRAGMA table_info(symbols)").fetchall()}
        if "receiver" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN receiver TEXT")
        if "scope" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN scope TEXT")
        if "evidence_id" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN evidence_id TEXT")
        if "evidence_json" not in cols:
            conn.execute("ALTER TABLE symbols ADD COLUMN evidence_json TEXT")
        state_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(source_batch_state)").fetchall()
        }
        if state_cols and "last_index_generation" not in state_cols:
            conn.execute(
                "ALTER TABLE source_batch_state ADD COLUMN last_index_generation INTEGER NOT NULL DEFAULT 0"
            )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS index_manifests ("
            "manifest_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, source_stream TEXT NOT NULL, "
            "index_generation INTEGER NOT NULL, batch_seq INTEGER NOT NULL, merkle_root TEXT, "
            "file_count INTEGER NOT NULL, symbol_count INTEGER NOT NULL, chunk_count INTEGER NOT NULL, "
            "edge_count INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        # Point lookups by (project_id, file_path, status) otherwise pick
        # idx_symbols_status and scan every symbol of the project (~100x
        # slower on a mid-sized repo); this is on the hot retrieval path.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_symbols_path_status ON "
            "symbols(project_id, file_path, status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_manifest_project ON "
            "index_manifests(project_id, source_stream, index_generation)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS work_chunks ("
            "chunk_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, entity_id TEXT NOT NULL, "
            "entity_external_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, text TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'active', updated_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_work_chunks_project ON work_chunks(project_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_work_chunks_entity ON work_chunks(entity_id)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS code_chunks ("
            "chunk_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, file_path TEXT NOT NULL, "
            "symbol_id TEXT, chunk_index INTEGER NOT NULL DEFAULT 0, "
            "kind TEXT NOT NULL DEFAULT 'symbol_body', language TEXT, source_stream TEXT, "
            "start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, "
            "content_hash TEXT NOT NULL, text TEXT NOT NULL, "
            "embed_text_hash TEXT, "
            "vector_status TEXT NOT NULL DEFAULT 'ready', "
            "status TEXT NOT NULL DEFAULT 'active', "
            "index_generation INTEGER NOT NULL DEFAULT 0, "
            "last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        chunk_cols = {row[1] for row in conn.execute("PRAGMA table_info(code_chunks)").fetchall()}
        if "embed_text_hash" not in chunk_cols:
            conn.execute("ALTER TABLE code_chunks ADD COLUMN embed_text_hash TEXT")
        if "vector_status" not in chunk_cols:
            conn.execute(
                "ALTER TABLE code_chunks ADD COLUMN vector_status TEXT NOT NULL DEFAULT 'ready'"
            )
        if "source_stream" not in chunk_cols:
            conn.execute("ALTER TABLE code_chunks ADD COLUMN source_stream TEXT")
        if "evidence_id" not in chunk_cols:
            conn.execute("ALTER TABLE code_chunks ADD COLUMN evidence_id TEXT")
        if "evidence_json" not in chunk_cols:
            conn.execute("ALTER TABLE code_chunks ADD COLUMN evidence_json TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_code_chunks_project ON code_chunks(project_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_code_chunks_symbol ON code_chunks(symbol_id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_code_chunks_path ON code_chunks(project_id, file_path)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_code_chunks_status ON code_chunks(project_id, status)"
        )
        chunks_fts = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='code_chunks_fts'"
        ).fetchone()
        if chunks_fts is None:
            conn.execute(
                "CREATE VIRTUAL TABLE code_chunks_fts USING fts5("
                "chunk_id UNINDEXED, file_path, text)"
            )
            # Backfill from existing active chunks
            for row in conn.execute(
                "SELECT chunk_id, file_path, text FROM code_chunks WHERE status = 'active'"
            ).fetchall():
                conn.execute(
                    "INSERT INTO code_chunks_fts (chunk_id, file_path, text) VALUES (?, ?, ?)",
                    (row[0], row[1], row[2]),
                )
        fts_exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='work_entities_fts'"
        ).fetchone()
        if fts_exists is None:
            conn.execute(
                "CREATE VIRTUAL TABLE work_entities_fts USING fts5("
                "entity_id UNINDEXED, entity_external_id UNINDEXED, title, body, derived_text)"
            )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS embedding_cache ("
            "embed_text_hash TEXT PRIMARY KEY, "
            "model TEXT NOT NULL, "
            "vector_json TEXT NOT NULL, "
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS summary_cache ("
            "summary_hash TEXT PRIMARY KEY, "
            "summary TEXT NOT NULL, "
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_embedding_cache_created "
            "ON embedding_cache(created_at, embed_text_hash)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_cache_created "
            "ON summary_cache(created_at, summary_hash)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sync_batch_ledger ("
            "project_id TEXT NOT NULL, source_stream TEXT NOT NULL, batch_seq INTEGER NOT NULL, "
            "applied_at TEXT NOT NULL DEFAULT (datetime('now')), "
            "PRIMARY KEY (project_id, source_stream, batch_seq))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS source_batch_state ("
            "project_id TEXT NOT NULL, source_stream TEXT NOT NULL, "
            "last_batch_seq INTEGER NOT NULL DEFAULT 0, "
            "last_index_generation INTEGER NOT NULL DEFAULT 0, "
            "updated_at TEXT NOT NULL DEFAULT (datetime('now')), "
            "PRIMARY KEY (project_id, source_stream))"
        )
        # Migrate legacy sync_batches into ledger as 'legacy' stream
        legacy_rows = conn.execute("SELECT project_id, batch_seq FROM sync_batches").fetchall()
        for row in legacy_rows:
            conn.execute(
                "INSERT OR IGNORE INTO sync_batch_ledger (project_id, source_stream, batch_seq) "
                "VALUES (?, 'legacy', ?)",
                (row[0], row[1]),
            )
            conn.execute(
                "INSERT INTO source_batch_state (project_id, source_stream, last_batch_seq, "
                "last_index_generation, updated_at) "
                "VALUES (?, 'legacy', ?, 0, datetime('now')) "
                "ON CONFLICT(project_id, source_stream) DO UPDATE SET "
                "last_batch_seq = MAX(source_batch_state.last_batch_seq, excluded.last_batch_seq)",
                (row[0], row[1]),
            )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS precise_symbols ("
            "precise_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, scip_symbol TEXT NOT NULL, "
            "display_name TEXT, kind TEXT, package_name TEXT, file_path TEXT, "
            "start_line INTEGER, end_line INTEGER, mapped_symbol_id TEXT, tool_name TEXT, "
            "status TEXT NOT NULL DEFAULT 'active', "
            "index_generation INTEGER NOT NULL DEFAULT 0, "
            "last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_symbols_project ON "
            "precise_symbols(project_id, status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_symbols_scip ON "
            "precise_symbols(project_id, scip_symbol)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_symbols_mapped ON "
            "precise_symbols(mapped_symbol_id)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS precise_occurrences ("
            "occurrence_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, scip_symbol TEXT NOT NULL, "
            "file_path TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, "
            "roles INTEGER NOT NULL DEFAULT 0, is_definition INTEGER NOT NULL DEFAULT 0, "
            "status TEXT NOT NULL DEFAULT 'active', "
            "index_generation INTEGER NOT NULL DEFAULT 0, "
            "last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_occ_project ON "
            "precise_occurrences(project_id, status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_occ_path ON "
            "precise_occurrences(project_id, file_path)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_precise_occ_symbol ON "
            "precise_occurrences(project_id, scip_symbol)"
        )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> None:
        with self.connection() as conn:
            conn.execute(sql, params)

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        cur = self._read_conn().execute(sql, params)
        try:
            return cur.fetchone()
        finally:
            # Reset the statement so the reused connection never pins a WAL
            # read snapshot between calls.
            cur.close()

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        cur = self._read_conn().execute(sql, params)
        try:
            return list(cur.fetchall())
        finally:
            cur.close()
