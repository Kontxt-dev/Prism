from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from app.intelligence.store import IntelligenceStore

CHUNK_SIZE = 800


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _chunk_id(project_id: str, entity_id: str, index: int) -> str:
    raw = f"{project_id}:{entity_id}:{index}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, raw))


def _derived_text(derived: dict[str, Any] | None) -> str:
    if not derived:
        return ""
    parts: list[str] = []
    for key in ("requirements", "decisions", "constraints", "open_questions"):
        values = derived.get(key) or []
        if isinstance(values, list):
            parts.extend(str(v) for v in values)
    return " ".join(parts)


class WorkIntelligenceRepository:
    def __init__(self, store: IntelligenceStore) -> None:
        self._store = store

    def upsert_entity_fts(
        self,
        *,
        project_id: str,
        entity_id: str,
        entity_external_id: str,
        title: str | None,
        body: str | None,
        derived: dict[str, Any] | None,
    ) -> None:
        derived_text = _derived_text(derived)
        self._store.execute(
            "DELETE FROM work_entities_fts WHERE entity_id = ?",
            (entity_id,),
        )
        self._store.execute(
            """
            INSERT INTO work_entities_fts (entity_id, entity_external_id, title, body, derived_text)
            VALUES (?, ?, ?, ?, ?)
            """,
            (entity_id, entity_external_id, title or "", body or "", derived_text),
        )

    def chunk_and_store(
        self,
        *,
        project_id: str,
        entity_id: str,
        entity_external_id: str,
        text: str,
    ) -> list[dict[str, Any]]:
        self._store.execute(
            "DELETE FROM work_chunks WHERE project_id = ? AND entity_id = ?",
            (project_id, entity_id),
        )
        if not text.strip():
            return []

        chunks: list[dict[str, Any]] = []
        words = text.split()
        current: list[str] = []
        current_len = 0
        chunk_index = 0

        for word in words:
            word_len = len(word) + 1
            if current and current_len + word_len > CHUNK_SIZE:
                chunk_text = " ".join(current)
                cid = _chunk_id(project_id, entity_id, chunk_index)
                self._store.execute(
                    """
                    INSERT INTO work_chunks
                    (chunk_id, project_id, entity_id, entity_external_id, chunk_index, text, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cid, project_id, entity_id, entity_external_id, chunk_index, chunk_text, _now_iso()),
                )
                chunks.append({"chunk_id": cid, "text": chunk_text, "chunk_index": chunk_index})
                chunk_index += 1
                current = [word]
                current_len = word_len
            else:
                current.append(word)
                current_len += word_len

        if current:
            chunk_text = " ".join(current)
            cid = _chunk_id(project_id, entity_id, chunk_index)
            self._store.execute(
                """
                INSERT INTO work_chunks
                (chunk_id, project_id, entity_id, entity_external_id, chunk_index, text, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, project_id, entity_id, entity_external_id, chunk_index, chunk_text, _now_iso()),
            )
            chunks.append({"chunk_id": cid, "text": chunk_text, "chunk_index": chunk_index})

        return chunks

    def search_fts(self, project_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.search_fts_for_project(project_id, query, limit=limit)

    def search_fts_for_project(
        self, project_id: str, query: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        # ORDER BY rank is required — without it, SQLite FTS5 returns MATCH
        # results in an unspecified (effectively insertion/rowid) order, so a
        # bare "LIMIT ?" truncates arbitrarily rather than keeping the most
        # relevant rows. This silently dropped genuinely relevant entities
        # from the result set whenever more than `limit` rows matched at
        # all, regardless of how well they actually matched.
        rows = self._store.fetchall(
            """
            SELECT DISTINCT f.entity_id, f.entity_external_id, f.title, f.body, f.derived_text
            FROM work_entities_fts f
            INNER JOIN work_chunks c ON c.entity_id = f.entity_id AND c.project_id = ?
            WHERE work_entities_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (project_id, query, limit),
        )
        return [dict(row) for row in rows]

    def delete_project_data(self, project_id: str) -> None:
        entity_ids = self._store.fetchall(
            "SELECT entity_id FROM work_chunks WHERE project_id = ?",
            (project_id,),
        )
        for row in entity_ids:
            self._store.execute(
                "DELETE FROM work_entities_fts WHERE entity_id = ?",
                (row["entity_id"],),
            )
        self._store.execute("DELETE FROM work_chunks WHERE project_id = ?", (project_id,))

    def list_chunks_for_entity(self, entity_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT chunk_id, text, chunk_index
            FROM work_chunks
            WHERE entity_id = ? AND status = 'active'
            ORDER BY chunk_index
            """,
            (entity_id,),
        )
        return [dict(row) for row in rows]
