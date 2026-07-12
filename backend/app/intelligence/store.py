from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.intelligence.schema import INTELLIGENCE_SCHEMA


class IntelligenceStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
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
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchone()

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return list(cur.fetchall())
