from __future__ import annotations

import re
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.enums import RecordStatus
from app.intelligence.errors import BatchSequenceGapError
from app.intelligence.evidence import make_chunk_evidence, make_symbol_evidence
from app.intelligence.hashing import chunk_id, edge_id, file_id, sha256_text, symbol_id
from app.intelligence.store import IntelligenceStore

_FTS_TOKEN_RE = re.compile(r"\w+")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _sanitize_fts_query(query: str) -> str:
    """Build a safe FTS5 MATCH expression from free-text user input.

    Raw natural-language text (punctuation, quotes, operators like AND/NOT)
    is not valid FTS5 query syntax and raises sqlite3.OperationalError.
    Each token is double-quoted so FTS5 treats it as a literal string
    rather than a keyword (AND/OR/NOT/NEAR) or column-filter syntax, then
    OR-joined for broad recall on natural-language questions.
    """
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return '""'
    quoted = ['"{}"'.format(t.replace('"', '""')) for t in tokens]
    return " OR ".join(quoted)


_FILESYSTEM_STREAMS = frozenset({"agent", "local"})


def _skip_local_ahead_delete(
    source_stream: str | None,
    local_hash: str | None,
    remote_hash: str | None,
) -> bool:
    if source_stream in _FILESYSTEM_STREAMS:
        return False
    return bool(local_hash) and (not remote_hash or local_hash != remote_hash)


class IntelligenceRepository:
    def __init__(self, store: IntelligenceStore) -> None:
        self._store = store

    def ensure_project(self, project_id: str) -> None:
        self._store.execute(
            """
            INSERT INTO project_index (project_id, status, updated_at)
            VALUES (?, 'pending', ?)
            ON CONFLICT(project_id) DO NOTHING
            """,
            (project_id, _now_iso()),
        )

    def allocate_next_index(
        self, project_id: str, *, source_stream: str
    ) -> tuple[int, int]:
        """Atomically allocate (index_generation, batch_seq) for a source stream."""
        self.ensure_project(project_id)
        with self._store.connection() as conn:
            row = conn.execute(
                """
                SELECT last_batch_seq, last_index_generation
                FROM source_batch_state
                WHERE project_id = ? AND source_stream = ?
                """,
                (project_id, source_stream),
            ).fetchone()
            if row is None:
                generation = 1
                batch_seq = 1
                conn.execute(
                    """
                    INSERT INTO source_batch_state (
                        project_id, source_stream, last_batch_seq,
                        last_index_generation, updated_at
                    ) VALUES (?, ?, 0, 0, ?)
                    """,
                    (project_id, source_stream, _now_iso()),
                )
            else:
                generation = int(row["last_index_generation"] or 0) + 1
                batch_seq = int(row["last_batch_seq"] or 0) + 1
                if generation < 1:
                    generation = 1
                if batch_seq < 1:
                    batch_seq = 1
            # Reservation is recorded when apply_batch completes; return next values only.
            return generation, batch_seq

    def get_project_index(self, project_id: str) -> dict[str, Any] | None:
        row = self._store.fetchone(
            "SELECT * FROM project_index WHERE project_id = ?",
            (project_id,),
        )
        return dict(row) if row else None

    def get_latest_manifest(
        self, project_id: str, *, source_stream: str | None = None
    ) -> dict[str, Any] | None:
        if source_stream:
            row = self._store.fetchone(
                """
                SELECT * FROM index_manifests
                WHERE project_id = ? AND source_stream = ?
                ORDER BY index_generation DESC, batch_seq DESC, created_at DESC
                LIMIT 1
                """,
                (project_id, source_stream),
            )
        else:
            row = self._store.fetchone(
                """
                SELECT * FROM index_manifests
                WHERE project_id = ?
                ORDER BY index_generation DESC, batch_seq DESC, created_at DESC
                LIMIT 1
                """,
                (project_id,),
            )
        return dict(row) if row else None

    def get_published_manifest(self, project_id: str) -> dict[str, Any] | None:
        project = self.get_project_index(project_id)
        if not project:
            return None
        manifest_id = project.get("published_manifest_id")
        if not manifest_id:
            return self.get_latest_manifest(project_id)
        row = self._store.fetchone(
            "SELECT * FROM index_manifests WHERE manifest_id = ?",
            (manifest_id,),
        )
        return dict(row) if row else self.get_latest_manifest(project_id)

    def find_batch_sequence_gap(self, project_id: str) -> dict[str, Any] | None:
        """Return the first contiguous gap across source streams, if any."""
        rows = self._store.fetchall(
            """
            SELECT source_stream, batch_seq
            FROM sync_batch_ledger
            WHERE project_id = ?
            ORDER BY source_stream ASC, batch_seq ASC
            """,
            (project_id,),
        )
        by_stream: dict[str, list[int]] = {}
        for row in rows:
            by_stream.setdefault(row["source_stream"], []).append(int(row["batch_seq"]))
        for stream, seqs in by_stream.items():
            expected = 1
            for seq in seqs:
                if seq > expected:
                    return {
                        "source_stream": stream,
                        "expected": expected,
                        "found": seq,
                    }
                expected = seq + 1
        return None

    def list_latest_manifests(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT * FROM index_manifests
            WHERE project_id = ?
            ORDER BY source_stream ASC, index_generation DESC, batch_seq DESC, created_at DESC
            """,
            (project_id,),
        )
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            stream = row["source_stream"]
            if stream not in latest:
                latest[stream] = dict(row)
        return list(latest.values())

    def is_batch_applied(
        self, project_id: str, batch_seq: int, *, source_stream: str = "default"
    ) -> bool:
        row = self._store.fetchone(
            "SELECT 1 FROM sync_batch_ledger WHERE project_id = ? AND source_stream = ? AND batch_seq = ?",
            (project_id, source_stream, batch_seq),
        )
        if row is not None:
            return True
        # Backward compatibility with legacy table
        if source_stream == "legacy":
            row = self._store.fetchone(
                "SELECT 1 FROM sync_batches WHERE project_id = ? AND batch_seq = ?",
                (project_id, batch_seq),
            )
        return row is not None

    def get_last_batch_seq(self, project_id: str, *, source_stream: str = "default") -> int:
        row = self._store.fetchone(
            "SELECT last_batch_seq FROM source_batch_state WHERE project_id = ? AND source_stream = ?",
            (project_id, source_stream),
        )
        if row is not None:
            return int(row["last_batch_seq"] or 0)
        if source_stream == "legacy":
            project = self.get_project_index(project_id)
            if project is None:
                return 0
            return int(project.get("last_batch_seq") or 0)
        return 0

    def get_last_index_generation(
        self, project_id: str, *, source_stream: str = "default"
    ) -> int:
        row = self._store.fetchone(
            "SELECT last_index_generation FROM source_batch_state WHERE project_id = ? AND source_stream = ?",
            (project_id, source_stream),
        )
        if row is not None:
            return int(row["last_index_generation"] or 0)
        if source_stream == "legacy":
            project = self.get_project_index(project_id)
            if project is None:
                return 0
            return int(project.get("index_generation") or 0)
        return 0

    def delete_project_data(self, project_id: str) -> None:
        with self._store.connection() as conn:
            conn.execute("DELETE FROM sync_batches WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM sync_batch_ledger WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM source_batch_state WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM graph_insights WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM graph_snapshots WHERE project_id = ?", (project_id,))
            conn.execute(
                "DELETE FROM symbols_fts WHERE symbol_id IN (SELECT symbol_id FROM symbols WHERE project_id = ?)",
                (project_id,),
            )
            conn.execute("DELETE FROM code_chunks WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM symbol_edges WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM symbols WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM files WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM project_index WHERE project_id = ?", (project_id,))

    def apply_batch(
        self,
        *,
        project_id: str,
        batch_seq: int,
        merkle_root: str | None,
        index_generation: int,
        status: str,
        deleted_paths: list[str],
        deleted_symbol_ids: list[str],
        renames: list[dict[str, str]],
        files: list[dict[str, Any]],
        symbols: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        source_stream: str = "default",
        chunks: list[dict[str, Any]] | None = None,
        replace_snapshot: bool = False,
    ) -> tuple[int, int]:
        if self.is_batch_applied(project_id, batch_seq, source_stream=source_stream):
            existing = self.get_project_index(project_id)
            return (
                int(existing["file_count"]) if existing else 0,
                int(existing["symbol_count"]) if existing else 0,
            )

        last_seq = self.get_last_batch_seq(project_id, source_stream=source_stream)
        if batch_seq <= last_seq:
            existing = self.get_project_index(project_id)
            return (
                int(existing["file_count"]) if existing else 0,
                int(existing["symbol_count"]) if existing else 0,
            )
        expected = last_seq + 1
        if batch_seq > expected:
            raise BatchSequenceGapError(
                project_id=project_id,
                source_stream=source_stream,
                expected=expected,
                got=batch_seq,
            )

        active_paths = {f["path"] for f in files}
        active_symbol_ids = set()
        for sym in symbols:
            sid = sym.get("symbol_id") or symbol_id(
                project_id,
                sym["file_path"],
                sym["qualified_name"],
                sym["signature_hash"],
            )
            active_symbol_ids.add(sid)
        chunk_rows = list(chunks or [])
        active_chunk_ids = {c["chunk_id"] for c in chunk_rows if c.get("chunk_id")}

        with self._store.connection() as conn:
            for rename in renames:
                conn.execute(
                    """
                    UPDATE files SET path = ?, last_seen_at = ?
                    WHERE project_id = ? AND path = ? AND status = 'active'
                    """,
                    (
                        rename["to_path"],
                        _now_iso(),
                        project_id,
                        rename["from_path"],
                    ),
                )
                conn.execute(
                    """
                    UPDATE symbols SET file_path = ?, last_seen_at = ?
                    WHERE project_id = ? AND file_path = ? AND status = 'active'
                    """,
                    (
                        rename["to_path"],
                        _now_iso(),
                        project_id,
                        rename["from_path"],
                    ),
                )

            for path in deleted_paths:
                row = conn.execute(
                    """
                    SELECT remote_hash, local_hash, source_stream
                    FROM files
                    WHERE project_id = ? AND path = ? AND status = 'active'
                    """,
                    (project_id, path),
                ).fetchone()
                if row:
                    local_hash = row["local_hash"]
                    remote_hash = row["remote_hash"]
                    if _skip_local_ahead_delete(source_stream, local_hash, remote_hash):
                        continue
                    if source_stream in _FILESYSTEM_STREAMS and remote_hash:
                        conn.execute(
                            """
                            UPDATE files
                            SET local_hash = NULL, content_hash = remote_hash,
                                source_stream = 'remote', last_seen_at = ?
                            WHERE project_id = ? AND path = ?
                            """,
                            (_now_iso(), project_id, path),
                        )
                        continue
                    stream = row["source_stream"] or "remote"
                    if source_stream in {"github", "local", "remote"} and stream not in {
                        "remote",
                        "github",
                        "local",
                        source_stream,
                    }:
                        continue
                fid = file_id(project_id, path)
                conn.execute(
                    """
                    UPDATE files SET status = ?, last_seen_at = ?
                    WHERE project_id = ? AND path = ?
                    """,
                    (RecordStatus.TOMBSTONED, _now_iso(), project_id, path),
                )
                conn.execute(
                    """
                    UPDATE symbols SET status = ?, last_seen_at = ?
                    WHERE project_id = ? AND file_path = ?
                    """,
                    (RecordStatus.TOMBSTONED, _now_iso(), project_id, path),
                )
                conn.execute(
                    "DELETE FROM symbols_fts WHERE symbol_id IN (SELECT symbol_id FROM symbols WHERE file_id = ?)",
                    (fid,),
                )
                conn.execute(
                    "UPDATE symbol_edges SET status = ? WHERE project_id = ? AND from_symbol_id IN (SELECT symbol_id FROM symbols WHERE file_id = ?)",
                    (RecordStatus.TOMBSTONED, project_id, fid),
                )

            for sid in deleted_symbol_ids:
                conn.execute(
                    "UPDATE symbols SET status = ?, last_seen_at = ? WHERE symbol_id = ?",
                    (RecordStatus.TOMBSTONED, _now_iso(), sid),
                )
                conn.execute("DELETE FROM symbols_fts WHERE symbol_id = ?", (sid,))
                conn.execute(
                    "UPDATE symbol_edges SET status = ? WHERE from_symbol_id = ? OR to_symbol_id = ?",
                    (RecordStatus.TOMBSTONED, sid, sid),
                )

            for file_row in files:
                fid = file_id(project_id, file_row["path"])
                stream = file_row.get("source_stream", "remote")
                remote_hash = file_row.get("remote_hash")
                local_hash = file_row.get("local_hash")
                if stream == "local":
                    local_hash = local_hash or file_row["content_hash"]
                else:
                    remote_hash = remote_hash or file_row["content_hash"]
                conn.execute(
                    """
                    INSERT INTO files (
                        file_id, project_id, path, content_hash, language, domain, file_class,
                        source_stream, remote_hash, local_hash, status, index_generation, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(project_id, path) DO UPDATE SET
                        content_hash = CASE
                            WHEN files.local_hash IS NOT NULL
                             AND files.local_hash != COALESCE(files.remote_hash, '')
                             AND excluded.source_stream IN ('github', 'remote', 'local')
                             AND excluded.source_stream != 'agent'
                             AND excluded.local_hash IS NULL
                            THEN files.content_hash
                            ELSE excluded.content_hash
                        END,
                        language = excluded.language,
                        domain = excluded.domain,
                        file_class = excluded.file_class,
                        source_stream = CASE
                            WHEN files.local_hash IS NOT NULL
                             AND files.local_hash != COALESCE(files.remote_hash, '')
                             AND excluded.source_stream IN ('github', 'remote', 'local')
                             AND excluded.local_hash IS NULL
                            THEN files.source_stream
                            ELSE excluded.source_stream
                        END,
                        remote_hash = COALESCE(excluded.remote_hash, files.remote_hash),
                        local_hash = COALESCE(excluded.local_hash, files.local_hash),
                        status = 'active',
                        index_generation = excluded.index_generation,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        fid,
                        project_id,
                        file_row["path"],
                        file_row["content_hash"],
                        file_row.get("language"),
                        file_row.get("domain"),
                        file_row.get("file_class") or "production",
                        stream,
                        remote_hash,
                        local_hash,
                        index_generation,
                        _now_iso(),
                    ),
                )

            for sym in symbols:
                fid = file_id(project_id, sym["file_path"])
                sid = sym.get("symbol_id") or symbol_id(
                    project_id,
                    sym["file_path"],
                    sym["qualified_name"],
                    sym["signature_hash"],
                )
                evidence = make_symbol_evidence(
                    project_id=project_id,
                    source_stream=source_stream,
                    file_path=sym["file_path"],
                    qualified_name=sym["qualified_name"],
                    signature_hash=sym["signature_hash"],
                    kind=sym["kind"],
                    start_line=int(sym["start_line"]),
                    end_line=int(sym["end_line"]),
                    symbol_id_value=sid,
                )
                evidence_id_value = evidence.evidence_id
                evidence_json = evidence.to_json()
                docstring = sym.get("docstring")
                summary = sym.get("summary")
                if docstring:
                    summary_status = "skipped"
                elif summary:
                    summary_status = "ready"
                elif len(sym.get("signature") or "") < 80:
                    summary_status = "skipped"
                else:
                    summary_status = "pending"
                conn.execute(
                    """
                    INSERT INTO symbols (
                        symbol_id, project_id, file_id, file_path, kind, name, qualified_name,
                        receiver, scope,
                        start_line, end_line, signature, docstring, body_snippet, signature_hash, summary,
                        evidence_id, evidence_json,
                        embed_text_hash, vector_status, summary_status,
                        status, index_generation, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(symbol_id) DO UPDATE SET
                        file_id = excluded.file_id,
                        file_path = excluded.file_path,
                        kind = excluded.kind,
                        name = excluded.name,
                        qualified_name = excluded.qualified_name,
                        receiver = excluded.receiver,
                        scope = excluded.scope,
                        start_line = excluded.start_line,
                        end_line = excluded.end_line,
                        signature = excluded.signature,
                        docstring = excluded.docstring,
                        body_snippet = COALESCE(excluded.body_snippet, symbols.body_snippet),
                        signature_hash = excluded.signature_hash,
                        summary = COALESCE(excluded.summary, symbols.summary),
                        evidence_id = excluded.evidence_id,
                        evidence_json = excluded.evidence_json,
                        embed_text_hash = CASE
                            WHEN symbols.file_path = excluded.file_path
                             AND symbols.qualified_name = excluded.qualified_name
                             AND COALESCE(symbols.signature, '') = COALESCE(excluded.signature, '')
                             AND COALESCE(symbols.docstring, '') = COALESCE(excluded.docstring, '')
                             AND COALESCE(symbols.body_snippet, '') = COALESCE(excluded.body_snippet, symbols.body_snippet, '')
                            THEN symbols.embed_text_hash
                            ELSE NULL
                        END,
                        vector_status = CASE
                            WHEN symbols.file_path = excluded.file_path
                             AND symbols.qualified_name = excluded.qualified_name
                             AND COALESCE(symbols.signature, '') = COALESCE(excluded.signature, '')
                             AND COALESCE(symbols.docstring, '') = COALESCE(excluded.docstring, '')
                             AND COALESCE(symbols.body_snippet, '') = COALESCE(excluded.body_snippet, symbols.body_snippet, '')
                            THEN symbols.vector_status
                            ELSE 'pending'
                        END,
                        summary_status = CASE
                            WHEN excluded.summary_status = 'skipped' THEN 'skipped'
                            WHEN excluded.summary IS NOT NULL THEN 'ready'
                            WHEN symbols.qualified_name = excluded.qualified_name
                             AND COALESCE(symbols.signature, '') = COALESCE(excluded.signature, '')
                             AND symbols.summary IS NOT NULL
                            THEN 'ready'
                            ELSE excluded.summary_status
                        END,
                        status = 'active',
                        index_generation = excluded.index_generation,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        sid,
                        project_id,
                        fid,
                        sym["file_path"],
                        sym["kind"],
                        sym["name"],
                        sym["qualified_name"],
                        sym.get("receiver"),
                        sym.get("scope"),
                        sym["start_line"],
                        sym["end_line"],
                        sym.get("signature"),
                        sym.get("docstring"),
                        sym.get("body_snippet"),
                        sym["signature_hash"],
                        summary,
                        evidence_id_value,
                        evidence_json,
                        None,
                        "pending",
                        summary_status,
                        index_generation,
                        _now_iso(),
                    ),
                )
                conn.execute("DELETE FROM symbols_fts WHERE symbol_id = ?", (sid,))
                stored_summary = conn.execute(
                    "SELECT summary FROM symbols WHERE symbol_id = ?", (sid,)
                ).fetchone()
                conn.execute(
                    """
                    INSERT INTO symbols_fts (symbol_id, qualified_name, signature, file_path, summary)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        sym["qualified_name"],
                        sym.get("signature") or "",
                        sym["file_path"],
                        (stored_summary[0] if stored_summary else None) or "",
                    ),
                )

            for chunk in chunk_rows:
                cid = chunk.get("chunk_id") or chunk_id(
                    project_id,
                    chunk["file_path"],
                    symbol_id_value=chunk.get("symbol_id"),
                    chunk_index=int(chunk.get("chunk_index") or 0),
                    content_hash=chunk["content_hash"],
                )
                evidence = make_chunk_evidence(
                    project_id=project_id,
                    source_stream=chunk.get("source_stream") or source_stream,
                    file_path=chunk["file_path"],
                    chunk_id_value=cid,
                    kind=chunk.get("kind") or "symbol_body",
                    start_line=int(chunk.get("start_line") or 0),
                    end_line=int(chunk.get("end_line") or 0),
                    content_hash=chunk["content_hash"],
                    symbol_id_value=chunk.get("symbol_id"),
                )
                evidence_id_value = evidence.evidence_id
                evidence_json = evidence.to_json()
                active_chunk_ids.add(cid)
                conn.execute(
                    """
                    INSERT INTO code_chunks (
                        chunk_id, project_id, file_path, symbol_id, chunk_index, kind, language, source_stream,
                        start_line, end_line, content_hash, text, evidence_id, evidence_json,
                        embed_text_hash, vector_status,
                        status, index_generation, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(chunk_id) DO UPDATE SET
                        file_path = excluded.file_path,
                        symbol_id = excluded.symbol_id,
                        chunk_index = excluded.chunk_index,
                        kind = excluded.kind,
                        language = excluded.language,
                        source_stream = excluded.source_stream,
                        start_line = excluded.start_line,
                        end_line = excluded.end_line,
                        content_hash = excluded.content_hash,
                        text = excluded.text,
                        evidence_id = excluded.evidence_id,
                        evidence_json = excluded.evidence_json,
                        embed_text_hash = CASE
                            WHEN excluded.content_hash != code_chunks.content_hash THEN NULL
                            ELSE COALESCE(code_chunks.embed_text_hash, excluded.embed_text_hash)
                        END,
                        vector_status = CASE
                            WHEN excluded.content_hash != code_chunks.content_hash THEN 'pending'
                            ELSE code_chunks.vector_status
                        END,
                        context_status = CASE
                            WHEN excluded.content_hash != code_chunks.content_hash THEN 'pending'
                            ELSE COALESCE(code_chunks.context_status, 'pending')
                        END,
                        model_context = CASE
                            WHEN excluded.content_hash != code_chunks.content_hash THEN NULL
                            ELSE code_chunks.model_context
                        END,
                        context_hash = CASE
                            WHEN excluded.content_hash != code_chunks.content_hash THEN NULL
                            ELSE code_chunks.context_hash
                        END,
                        status = 'active',
                        index_generation = excluded.index_generation,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        cid,
                        project_id,
                        chunk["file_path"],
                        chunk.get("symbol_id"),
                        int(chunk.get("chunk_index") or 0),
                        chunk.get("kind") or "symbol_body",
                        chunk.get("language"),
                        chunk.get("source_stream"),
                        int(chunk.get("start_line") or 1),
                        int(chunk.get("end_line") or 1),
                        chunk["content_hash"],
                        chunk["text"],
                        evidence_id_value,
                        evidence_json,
                        None,
                        "pending",
                        index_generation,
                        _now_iso(),
                    ),
                )
                conn.execute("DELETE FROM code_chunks_fts WHERE chunk_id = ?", (cid,))
                conn.execute(
                    """
                    INSERT INTO code_chunks_fts (chunk_id, file_path, text)
                    VALUES (?, ?, ?)
                    """,
                    (cid, chunk["file_path"], chunk["text"]),
                )

            for edge in edges:
                eid = edge.get("edge_id") or edge_id(
                    edge["from_symbol_id"],
                    edge.get("to_symbol_id") or edge.get("to_qualified_name", ""),
                    edge["edge_type"],
                )
                conn.execute(
                    """
                    INSERT INTO symbol_edges (
                        edge_id, project_id, from_symbol_id, to_symbol_id,
                        to_qualified_name, edge_type, confidence, confidence_label, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
                    ON CONFLICT(edge_id) DO UPDATE SET
                        to_symbol_id = excluded.to_symbol_id,
                        to_qualified_name = excluded.to_qualified_name,
                        confidence = excluded.confidence,
                        confidence_label = excluded.confidence_label,
                        status = 'active'
                    """,
                    (
                        eid,
                        project_id,
                        edge["from_symbol_id"],
                        edge.get("to_symbol_id"),
                        edge.get("to_qualified_name"),
                        edge["edge_type"],
                        edge.get("confidence", 1.0),
                        edge.get("confidence_label", "extracted"),
                    ),
                )

            if replace_snapshot:
                # Retire files absent from this snapshot, preserving hybrid local-ahead paths.
                if active_paths:
                    placeholders = ",".join("?" for _ in active_paths)
                    stale_files = conn.execute(
                        f"""
                        SELECT path, remote_hash, local_hash, source_stream FROM files
                        WHERE project_id = ? AND status = 'active'
                          AND path NOT IN ({placeholders})
                        """,
                        (project_id, *sorted(active_paths)),
                    ).fetchall()
                else:
                    stale_files = conn.execute(
                        """
                        SELECT path, remote_hash, local_hash, source_stream FROM files
                        WHERE project_id = ? AND status = 'active'
                        """,
                        (project_id,),
                    ).fetchall()
                for row in stale_files:
                    path = row["path"]
                    local_hash = row["local_hash"]
                    remote_hash = row["remote_hash"]
                    # Keep agent WIP that diverges from remote.
                    if _skip_local_ahead_delete(source_stream, local_hash, remote_hash):
                        continue
                    if source_stream in _FILESYSTEM_STREAMS and remote_hash:
                        conn.execute(
                            """
                            UPDATE files
                            SET local_hash = NULL, content_hash = remote_hash,
                                source_stream = 'remote', last_seen_at = ?
                            WHERE project_id = ? AND path = ?
                            """,
                            (_now_iso(), project_id, path),
                        )
                        continue
                    # Only retire rows owned by this ingest stream (or unmatched remote baseline).
                    stream = row["source_stream"] or "remote"
                    if source_stream in {"github", "local", "remote"} and stream not in {
                        "remote",
                        "github",
                        "local",
                        source_stream,
                    }:
                        continue
                    fid = file_id(project_id, path)
                    conn.execute(
                        """
                        UPDATE files SET status = ?, last_seen_at = ?
                        WHERE project_id = ? AND path = ?
                        """,
                        (RecordStatus.TOMBSTONED, _now_iso(), project_id, path),
                    )
                    conn.execute(
                        """
                        UPDATE symbols SET status = ?, last_seen_at = ?
                        WHERE project_id = ? AND file_path = ?
                        """,
                        (RecordStatus.TOMBSTONED, _now_iso(), project_id, path),
                    )
                    conn.execute(
                        "DELETE FROM symbols_fts WHERE symbol_id IN "
                        "(SELECT symbol_id FROM symbols WHERE file_id = ?)",
                        (fid,),
                    )
                    conn.execute(
                        """
                        UPDATE symbol_edges SET status = ?
                        WHERE project_id = ? AND from_symbol_id IN
                          (SELECT symbol_id FROM symbols WHERE file_id = ?)
                        """,
                        (RecordStatus.TOMBSTONED, project_id, fid),
                    )
                    conn.execute(
                        """
                        UPDATE code_chunks SET status = ?, last_seen_at = ?
                        WHERE project_id = ? AND file_path = ?
                        """,
                        (RecordStatus.TOMBSTONED, _now_iso(), project_id, path),
                    )
                    conn.execute(
                        """
                        DELETE FROM code_chunks_fts
                        WHERE chunk_id IN (
                            SELECT chunk_id FROM code_chunks
                            WHERE project_id = ? AND file_path = ?
                        )
                        """,
                        (project_id, path),
                    )

                # Retire superseded symbols on paths that were reparsed in this snapshot.
                if active_paths and active_symbol_ids:
                    path_ph = ",".join("?" for _ in active_paths)
                    sid_ph = ",".join("?" for _ in active_symbol_ids)
                    stale_syms = conn.execute(
                        f"""
                        SELECT symbol_id FROM symbols
                        WHERE project_id = ? AND status = 'active'
                          AND file_path IN ({path_ph})
                          AND symbol_id NOT IN ({sid_ph})
                        """,
                        (project_id, *sorted(active_paths), *sorted(active_symbol_ids)),
                    ).fetchall()
                    for row in stale_syms:
                        sid = row["symbol_id"]
                        conn.execute(
                            "UPDATE symbols SET status = ?, last_seen_at = ? WHERE symbol_id = ?",
                            (RecordStatus.TOMBSTONED, _now_iso(), sid),
                        )
                        conn.execute("DELETE FROM symbols_fts WHERE symbol_id = ?", (sid,))
                        conn.execute(
                            """
                            UPDATE symbol_edges SET status = ?
                            WHERE from_symbol_id = ? OR to_symbol_id = ?
                            """,
                            (RecordStatus.TOMBSTONED, sid, sid),
                        )
                        conn.execute(
                            """
                            UPDATE code_chunks SET status = ?, last_seen_at = ?
                            WHERE symbol_id = ?
                            """,
                            (RecordStatus.TOMBSTONED, _now_iso(), sid),
                        )
                        conn.execute(
                            """
                            DELETE FROM code_chunks_fts
                            WHERE chunk_id IN (
                                SELECT chunk_id FROM code_chunks WHERE symbol_id = ?
                            )
                            """,
                            (sid,),
                        )

                if active_chunk_ids and active_paths:
                    cid_ph = ",".join("?" for _ in active_chunk_ids)
                    path_ph = ",".join("?" for _ in active_paths)
                    conn.execute(
                        f"""
                        UPDATE code_chunks SET status = ?, last_seen_at = ?
                        WHERE project_id = ? AND status = 'active'
                          AND file_path IN ({path_ph})
                          AND chunk_id NOT IN ({cid_ph})
                        """,
                        (
                            RecordStatus.TOMBSTONED,
                            _now_iso(),
                            project_id,
                            *sorted(active_paths),
                            *sorted(active_chunk_ids),
                        ),
                    )
                    conn.execute(
                        """
                        DELETE FROM code_chunks_fts
                        WHERE chunk_id IN (
                            SELECT chunk_id FROM code_chunks
                            WHERE project_id = ? AND status = 'tombstoned'
                        )
                        """,
                        (project_id,),
                    )

            file_count = conn.execute(
                "SELECT COUNT(*) FROM files WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchone()[0]
            symbol_count = conn.execute(
                "SELECT COUNT(*) FROM symbols WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchone()[0]
            chunk_count = conn.execute(
                "SELECT COUNT(*) FROM code_chunks WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchone()[0]
            edge_count = conn.execute(
                "SELECT COUNT(*) FROM symbol_edges WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchone()[0]

            conn.execute(
                """
                INSERT INTO project_index (
                    project_id, merkle_root, index_generation, status,
                    file_count, symbol_count, last_batch_seq, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    merkle_root = excluded.merkle_root,
                    index_generation = excluded.index_generation,
                    status = excluded.status,
                    file_count = excluded.file_count,
                    symbol_count = excluded.symbol_count,
                    last_batch_seq = excluded.last_batch_seq,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    merkle_root,
                    index_generation,
                    status,
                    file_count,
                    symbol_count,
                    batch_seq,
                    _now_iso(),
                ),
            )
            conn.execute(
                "INSERT INTO sync_batch_ledger (project_id, source_stream, batch_seq) VALUES (?, ?, ?)",
                (project_id, source_stream, batch_seq),
            )
            manifest_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO index_manifests (
                    manifest_id, project_id, source_stream, index_generation, batch_seq,
                    merkle_root, file_count, symbol_count, chunk_count, edge_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    manifest_id,
                    project_id,
                    source_stream,
                    index_generation,
                    batch_seq,
                    merkle_root,
                    int(file_count),
                    int(symbol_count),
                    int(chunk_count),
                    int(edge_count),
                    _now_iso(),
                ),
            )
            # Publish effective snapshot after contiguous snapshot replaces or ready states.
            if replace_snapshot or status in {"ready_structural", "ready_semantic"}:
                conn.execute(
                    """
                    UPDATE project_index
                    SET published_manifest_id = ?, updated_at = ?
                    WHERE project_id = ?
                    """,
                    (manifest_id, _now_iso(), project_id),
                )
            conn.execute(
                """
                INSERT INTO source_batch_state (
                    project_id, source_stream, last_batch_seq, last_index_generation, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, source_stream) DO UPDATE SET
                    last_batch_seq = excluded.last_batch_seq,
                    last_index_generation = MAX(
                        source_batch_state.last_index_generation, excluded.last_index_generation
                    ),
                    updated_at = excluded.updated_at
                """,
                (project_id, source_stream, batch_seq, index_generation, _now_iso()),
            )
            # Keep legacy sync_batches for backward compatibility
            conn.execute(
                "INSERT OR IGNORE INTO sync_batches (project_id, batch_seq) VALUES (?, ?)",
                (project_id, batch_seq),
            )

        self.resolve_edges(project_id)
        return int(file_count), int(symbol_count)

    def resolve_edges(self, project_id: str) -> None:
        with self._store.connection() as conn:
            conn.execute(
                """
                UPDATE symbol_edges
                SET to_symbol_id = (
                    SELECT s.symbol_id FROM symbols s
                    WHERE s.project_id = symbol_edges.project_id
                      AND s.status = 'active'
                      AND (
                        s.qualified_name = symbol_edges.to_qualified_name
                        OR s.name = symbol_edges.to_qualified_name
                        OR s.qualified_name LIKE '%' || '.' || symbol_edges.to_qualified_name
                        OR symbol_edges.to_qualified_name LIKE '%' || '.' || s.name
                      )
                    ORDER BY LENGTH(s.qualified_name) ASC
                    LIMIT 1
                )
                WHERE project_id = ? AND status = 'active'
                  AND to_symbol_id IS NULL AND to_qualified_name IS NOT NULL
                """,
                (project_id,),
            )

    def _neighbor_symbol_ids(
        self,
        project_id: str,
        symbol_id_value: str,
        *,
        direction: str,
    ) -> list[str]:
        if direction == "callers":
            rows = self._store.fetchall(
                """
                SELECT DISTINCT e.from_symbol_id AS sid FROM symbol_edges e
                WHERE e.project_id = ? AND e.to_symbol_id = ? AND e.status = 'active'
                """,
                (project_id, symbol_id_value),
            )
        else:
            rows = self._store.fetchall(
                """
                SELECT DISTINCT e.to_symbol_id AS sid FROM symbol_edges e
                WHERE e.project_id = ? AND e.from_symbol_id = ? AND e.status = 'active'
                  AND e.to_symbol_id IS NOT NULL
                """,
                (project_id, symbol_id_value),
            )
        return [str(r["sid"]) for r in rows if r["sid"]]

    def list_test_symbols_for(self, project_id: str, symbol_id_value: str) -> list[dict[str, Any]]:
        """Return symbols in test files that test the given production symbol."""
        rows = self._store.fetchall(
            """
            SELECT s.symbol_id, s.qualified_name, s.file_path, s.start_line, s.end_line, s.kind
            FROM symbol_edges e
            JOIN symbols s ON s.symbol_id = e.from_symbol_id
            WHERE e.project_id = ? AND e.to_symbol_id = ? AND e.status = 'active'
              AND e.edge_type = 'tests' AND s.status = 'active'
            LIMIT 20
            """,
            (project_id, symbol_id_value),
        )
        return [dict(row) for row in rows]

    def list_test_symbols_for_file(self, project_id: str, prod_file_path: str) -> list[dict[str, Any]]:
        """Return test symbols linked to any symbol in a production file."""
        from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file

        rows = self._store.fetchall(
            """
            SELECT DISTINCT ts.symbol_id, ts.qualified_name, ts.file_path,
                   ts.start_line, ts.end_line, ts.kind
            FROM symbols ps
            JOIN symbol_edges e ON e.to_symbol_id = ps.symbol_id
            JOIN symbols ts ON ts.symbol_id = e.from_symbol_id
            WHERE ps.project_id = ? AND ps.file_path = ? AND ps.status = 'active'
              AND e.project_id = ? AND e.edge_type = 'tests' AND e.status = 'active'
              AND ts.status = 'active'
            LIMIT 20
            """,
            (project_id, prod_file_path, project_id),
        )
        results = [dict(row) for row in rows]
        if results:
            return results

        guessed_paths = guess_mirror_test_paths(prod_file_path)
        if not guessed_paths:
            return []
        placeholders = ",".join("?" for _ in guessed_paths)
        mirror_rows = self._store.fetchall(
            f"""
            SELECT symbol_id, qualified_name, file_path, start_line, end_line, kind
            FROM symbols
            WHERE project_id = ? AND status = 'active' AND file_path IN ({placeholders})
            LIMIT 20
            """,
            (project_id, *guessed_paths),
        )
        return [dict(row) for row in mirror_rows if is_test_file(row["file_path"])]

    def get_symbol_context(self, project_id: str, symbol_id_value: str, hops: int = 2) -> dict[str, Any]:
        symbol = self.get_symbol(project_id, symbol_id_value)
        if symbol is None:
            return {"symbol": None, "callers": [], "callees": [], "unresolved_edges": []}

        hops = max(1, min(hops, 5))
        caller_ids: set[str] = set()
        callee_ids: set[str] = set()

        frontier = {symbol_id_value}
        for depth in range(1, hops + 1):
            next_frontier: set[str] = set()
            for sid in frontier:
                for cid in self._neighbor_symbol_ids(project_id, sid, direction="callers"):
                    if cid not in caller_ids and cid != symbol_id_value:
                        caller_ids.add(cid)
                        if depth < hops:
                            next_frontier.add(cid)
                for cid in self._neighbor_symbol_ids(project_id, sid, direction="callees"):
                    if cid not in callee_ids and cid != symbol_id_value:
                        callee_ids.add(cid)
                        if depth < hops:
                            next_frontier.add(cid)
            frontier = next_frontier
            if not frontier:
                break

        callers = [
            dict(row)
            for sid in list(caller_ids)[:50]
            if (row := self.get_symbol(project_id, sid)) is not None
        ]
        callees = [
            dict(row)
            for sid in list(callee_ids)[:50]
            if (row := self.get_symbol(project_id, sid)) is not None
        ]
        unresolved = self._store.fetchall(
            """
            SELECT * FROM symbol_edges
            WHERE project_id = ? AND from_symbol_id = ? AND status = 'active'
              AND to_symbol_id IS NULL AND to_qualified_name IS NOT NULL
            LIMIT 50
            """,
            (project_id, symbol_id_value),
        )
        return {
            "symbol": dict(symbol),
            "callers": callers,
            "callees": callees,
            "unresolved_edges": [dict(r) for r in unresolved],
        }

    def resolve_symbol_at_line(
        self,
        project_id: str,
        path: str,
        line: int,
        *,
        project_root_name: str | None = None,
    ) -> dict[str, Any] | None:
        from app.intelligence.path_normalize import normalize_repo_relative_path

        for candidate in normalize_repo_relative_path(
            path, project_root_name=project_root_name
        ):
            row = self._store.fetchone(
                """
                SELECT * FROM symbols
                WHERE project_id = ? AND file_path = ? AND status = 'active'
                  AND start_line <= ? AND end_line >= ?
                ORDER BY (end_line - start_line) ASC
                LIMIT 1
                """,
                (project_id, candidate, line, line),
            )
            if row:
                return dict(row)
        return None

    def get_symbol(self, project_id: str, symbol_id_value: str) -> dict[str, Any] | None:
        row = self._store.fetchone(
            """
            SELECT * FROM symbols
            WHERE project_id = ? AND symbol_id = ? AND status = 'active'
            """,
            (project_id, symbol_id_value),
        )
        return dict(row) if row else None

    def get_symbol_any(
        self, project_ids: list[str], symbol_id_value: str
    ) -> dict[str, Any] | None:
        for pid in project_ids:
            row = self.get_symbol(pid, symbol_id_value)
            if row:
                return row
        return None

    def list_neighbor_symbols_union(
        self,
        project_ids: list[str],
        symbol_ids: list[str],
        *,
        limit_per: int = 4,
    ) -> dict[str, list[dict[str, Any]]]:
        if not symbol_ids or not project_ids:
            return {}
        result: dict[str, list[dict[str, Any]]] = {sid: [] for sid in symbol_ids}
        placeholders = ",".join("?" for _ in project_ids)
        for sid in symbol_ids:
            edges = self._store.fetchall(
                f"""
                SELECT e.from_symbol_id, e.to_symbol_id, e.edge_type, e.confidence
                FROM symbol_edges e
                WHERE e.project_id IN ({placeholders}) AND e.status = 'active'
                  AND (e.from_symbol_id = ? OR e.to_symbol_id = ?)
                ORDER BY e.confidence DESC
                LIMIT ?
                """,
                (*project_ids, sid, sid, limit_per * 2),
            )
            seen: set[str] = set()
            for edge in edges:
                other = (
                    edge["to_symbol_id"]
                    if edge["from_symbol_id"] == sid
                    else edge["from_symbol_id"]
                )
                if not other or other in seen or other == sid:
                    continue
                symbol = self.get_symbol_any(project_ids, other)
                if not symbol:
                    continue
                seen.add(other)
                row = dict(symbol)
                row["edge_type"] = edge["edge_type"]
                result[sid].append(row)
                if len(result[sid]) >= limit_per:
                    break
        return result

    def tombstone_paths(self, project_id: str, paths: list[str]) -> list[str]:
        if not paths:
            return []
        symbol_ids = self.list_symbol_ids_for_paths(project_id, paths)
        placeholders = ",".join("?" for _ in paths)
        with self._store.connection() as conn:
            conn.execute(
                f"""
                UPDATE files SET status = 'tombstoned', last_seen_at = ?
                WHERE project_id = ? AND path IN ({placeholders}) AND status = 'active'
                """,
                (_now_iso(), project_id, *paths),
            )
            conn.execute(
                f"""
                UPDATE symbols SET status = 'tombstoned', last_seen_at = ?
                WHERE project_id = ? AND file_path IN ({placeholders}) AND status = 'active'
                """,
                (_now_iso(), project_id, *paths),
            )
            conn.execute(
                "DELETE FROM symbols_fts WHERE symbol_id IN ("
                "SELECT symbol_id FROM symbols WHERE project_id = ? AND status = 'tombstoned'"
                " AND file_path IN (" + placeholders + "))",
                (project_id, *paths),
            )
        return symbol_ids

    def search_fts(self, project_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        from app.intelligence.fts import normalize_fts_query

        fts_query = normalize_fts_query(query)
        if not fts_query:
            return []
        rows = self._store.fetchall(
            """
            SELECT s.*, bm25(symbols_fts) AS score
            FROM symbols_fts
            JOIN symbols s ON s.symbol_id = symbols_fts.symbol_id
            WHERE symbols_fts MATCH ? AND s.project_id = ? AND s.status = 'active'
            ORDER BY score
            LIMIT ?
            """,
            (fts_query, project_id, limit),
        )
        return [dict(r) for r in rows]

    def search_exact_identifiers(
        self,
        project_id: str,
        identifiers: list[str],
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Exact / case-insensitive name and qualified_name matches."""
        if not identifiers:
            return []
        hits: list[dict[str, Any]] = []
        seen: set[str] = set()
        for ident in identifiers[:12]:
            needle = ident.strip()
            if not needle:
                continue
            rows = self._store.fetchall(
                """
                SELECT s.*,
                       CASE
                         WHEN lower(s.qualified_name) = lower(?) THEN 0
                         WHEN lower(s.name) = lower(?) THEN 1
                         WHEN lower(s.qualified_name) LIKE lower(?) THEN 2
                         ELSE 3
                       END AS rank_bucket
                FROM symbols s
                WHERE s.project_id = ? AND s.status = 'active'
                  AND (
                    lower(s.name) = lower(?)
                    OR lower(s.qualified_name) = lower(?)
                    OR lower(s.qualified_name) LIKE lower(?)
                    OR lower(s.qualified_name) LIKE lower(?)
                  )
                ORDER BY rank_bucket, s.qualified_name
                LIMIT ?
                """,
                (
                    needle,
                    needle,
                    f"%.{needle}",
                    project_id,
                    needle,
                    needle,
                    f"%.{needle}",
                    f"{needle}.%",
                    limit,
                ),
            )
            for row in rows:
                sid = row["symbol_id"]
                if sid in seen:
                    continue
                seen.add(sid)
                item = dict(row)
                # Convert rank buckets to descending score-like values for fusion
                item["score"] = 1.0 / (1 + int(item.pop("rank_bucket", 3)))
                hits.append(item)
                if len(hits) >= limit:
                    return hits
        return hits

    def search_paths(
        self,
        project_id: str,
        *,
        query: str,
        path_hints: list[str] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Path localization: return module symbols for matching files."""
        needles: list[str] = []
        for hint in path_hints or []:
            if hint.strip():
                needles.append(hint.strip().replace("\\", "/"))
        for token in re.findall(r"[A-Za-z0-9_./\\-]+", query):
            tok = token.replace("\\", "/")
            if "/" in tok or "." in tok or tok.endswith(
                (".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".java")
            ):
                needles.append(tok)
        # Basename tokens from free text
        for token in re.findall(r"[A-Za-z_][\w-]{2,}", query):
            needles.append(token)
        needles = list(dict.fromkeys(needles))[:20]
        if not needles:
            return []

        file_rows = self._store.fetchall(
            """
            SELECT path, file_class, domain, language
            FROM files
            WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        matched_paths: list[tuple[str, float]] = []
        for row in file_rows:
            path = str(row["path"]).replace("\\", "/")
            lowered = path.lower()
            score = 0.0
            for needle in needles:
                n = needle.lower()
                if not n:
                    continue
                if lowered == n or lowered.endswith("/" + n) or lowered.endswith(n):
                    score = max(score, 1.0)
                elif n in lowered:
                    score = max(score, 0.7)
                else:
                    base = lowered.rsplit("/", 1)[-1]
                    stem = base.rsplit(".", 1)[0]
                    if stem == n or base == n:
                        score = max(score, 0.9)
            if score > 0:
                matched_paths.append((path, score))
        matched_paths.sort(key=lambda item: item[1], reverse=True)
        matched_paths = matched_paths[:limit]
        if not matched_paths:
            return []

        out: list[dict[str, Any]] = []
        for path, path_score in matched_paths:
            rows = self._store.fetchall(
                """
                SELECT s.*
                FROM symbols s
                WHERE s.project_id = ? AND s.file_path = ? AND s.status = 'active'
                ORDER BY CASE s.kind WHEN 'module' THEN 0 WHEN 'class' THEN 1 ELSE 2 END,
                         s.start_line
                LIMIT 8
                """,
                (project_id, path),
            )
            if not rows:
                continue
            # Prefer module, else first symbol
            primary = dict(rows[0])
            primary["score"] = path_score
            primary["file_class"] = None
            out.append(primary)
            for row in rows[1:3]:
                item = dict(row)
                item["score"] = path_score * 0.85
                out.append(item)
        return out[:limit]

    def search_chunks_fts(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 20,
        path_filter: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Sparse/lexical BM25 over code chunk bodies (exact content channel)."""
        from app.intelligence.fts import normalize_fts_phrase, normalize_fts_query

        fts_query = normalize_fts_phrase(query) or normalize_fts_query(query)
        if not fts_query:
            return []
        rows = self._store.fetchall(
            """
            SELECT c.chunk_id, c.file_path, c.symbol_id, c.kind, c.start_line, c.end_line,
                   c.text, c.evidence_id, c.evidence_json, bm25(code_chunks_fts) AS score
            FROM code_chunks_fts
            JOIN code_chunks c ON c.chunk_id = code_chunks_fts.chunk_id
            WHERE code_chunks_fts MATCH ?
              AND c.project_id = ?
              AND c.status = 'active'
            ORDER BY score
            LIMIT ?
            """,
            (fts_query, project_id, max(limit * 3, limit)),
        )
        allowed = None
        if path_filter:
            allowed = {p.replace("\\", "/") for p in path_filter}

        out: list[dict[str, Any]] = []
        seen_chunks: set[str] = set()
        for row in rows:
            path = str(row["file_path"]).replace("\\", "/")
            if allowed is not None and path not in allowed:
                continue
            cid = row["chunk_id"]
            if cid in seen_chunks:
                continue
            seen_chunks.add(cid)
            item: dict[str, Any] = {}
            sid = row["symbol_id"]
            if sid:
                symbol = self.get_symbol(project_id, sid)
                if symbol:
                    item.update(symbol)
            else:
                module_rows = self._store.fetchall(
                    """
                    SELECT * FROM symbols
                    WHERE project_id = ? AND file_path = ? AND status = 'active'
                    ORDER BY CASE kind WHEN 'module' THEN 0 ELSE 1 END, start_line
                    LIMIT 1
                    """,
                    (project_id, path),
                )
                if module_rows:
                    item.update(dict(module_rows[0]))
            raw = float(row["score"] or 0.0)
            item.update(
                {
                    "hit_id": f"chunk:{cid}",
                    "chunk_id": cid,
                    "chunk_text": row["text"],
                    "chunk_kind": row["kind"],
                    "chunk_start_line": row["start_line"],
                    "chunk_end_line": row["end_line"],
                    "file_path": path,
                    "symbol_id": sid,
                    "evidence_id": row["evidence_id"],
                    "evidence_json": json.loads(row["evidence_json"])
                    if row["evidence_json"]
                    else None,
                    "score": 1.0 / (1.0 + abs(raw)),
                }
            )
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def list_neighbor_symbols(
        self,
        project_id: str,
        symbol_ids: list[str],
        *,
        limit_per: int = 4,
    ) -> dict[str, list[dict[str, Any]]]:
        """1-hop graph neighbors for search-time expansion."""
        if not symbol_ids:
            return {}
        result: dict[str, list[dict[str, Any]]] = {sid: [] for sid in symbol_ids}
        for sid in symbol_ids:
            edges = self._store.fetchall(
                """
                SELECT e.from_symbol_id, e.to_symbol_id, e.edge_type, e.confidence
                FROM symbol_edges e
                WHERE e.project_id = ? AND e.status = 'active'
                  AND (e.from_symbol_id = ? OR e.to_symbol_id = ?)
                ORDER BY e.confidence DESC
                LIMIT ?
                """,
                (project_id, sid, sid, limit_per * 2),
            )
            seen: set[str] = set()
            for edge in edges:
                other = (
                    edge["to_symbol_id"]
                    if edge["from_symbol_id"] == sid
                    else edge["from_symbol_id"]
                )
                if not other or other in seen or other == sid:
                    continue
                symbol = self.get_symbol(project_id, other)
                if not symbol:
                    continue
                seen.add(other)
                row = dict(symbol)
                row["edge_type"] = edge["edge_type"]
                result[sid].append(row)
                if len(result[sid]) >= limit_per:
                    break
        return result

    def list_symbols_in_file(
        self,
        project_id: str,
        file_path: str,
        *,
        kinds: list[str] | None = None,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        """Return active symbols in a file, optionally filtered by kind."""
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            rows = self._store.fetchall(
                f"""
                SELECT * FROM symbols
                WHERE project_id = ? AND file_path = ? AND status = 'active'
                  AND lower(kind) IN ({placeholders})
                ORDER BY start_line ASC
                LIMIT ?
                """,
                (project_id, file_path, *[k.lower() for k in kinds], limit),
            )
        else:
            rows = self._store.fetchall(
                """
                SELECT * FROM symbols
                WHERE project_id = ? AND file_path = ? AND status = 'active'
                ORDER BY start_line ASC
                LIMIT ?
                """,
                (project_id, file_path, limit),
            )
        return [dict(r) for r in rows]

    def get_file_classes(self, project_id: str, paths: list[str]) -> dict[str, str]:
        if not paths:
            return {}
        placeholders = ",".join("?" for _ in paths)
        rows = self._store.fetchall(
            f"""
            SELECT path, file_class FROM files
            WHERE project_id = ? AND path IN ({placeholders})
            """,
            (project_id, *paths),
        )
        return {str(r["path"]): str(r["file_class"] or "production") for r in rows}

    def list_active_symbol_ids(self, project_id: str) -> list[str]:
        rows = self._store.fetchall(
            "SELECT symbol_id FROM symbols WHERE project_id = ? AND status = 'active'",
            (project_id,),
        )
        return [str(r["symbol_id"]) for r in rows]

    def list_symbol_ids_for_paths(self, project_id: str, paths: list[str]) -> list[str]:
        if not paths:
            return []
        placeholders = ",".join("?" for _ in paths)
        rows = self._store.fetchall(
            f"""
            SELECT symbol_id FROM symbols
            WHERE project_id = ? AND file_path IN ({placeholders})
            """,
            (project_id, *paths),
        )
        return [str(r["symbol_id"]) for r in rows]

    def update_symbol_summary(self, project_id: str, symbol_id_value: str, summary: str) -> None:
        with self._store.connection() as conn:
            conn.execute(
                """
                UPDATE symbols
                SET summary = ?, summary_status = 'ready', vector_status = 'pending',
                    embed_text_hash = NULL, last_seen_at = ?
                WHERE project_id = ? AND symbol_id = ? AND status = 'active'
                """,
                (summary, _now_iso(), project_id, symbol_id_value),
            )
            conn.execute(
                """
                UPDATE symbols_fts SET summary = ?
                WHERE symbol_id = ?
                """,
                (summary, symbol_id_value),
            )

    def update_symbol_summary_status(
        self, project_id: str, symbol_id_value: str, status: str
    ) -> None:
        with self._store.connection() as conn:
            conn.execute(
                """
                UPDATE symbols
                SET summary_status = ?, last_seen_at = ?
                WHERE project_id = ? AND symbol_id = ? AND status = 'active'
                """,
                (status, _now_iso(), project_id, symbol_id_value),
            )

    def get_embedding_cache(self, hashes: list[str], *, model: str) -> dict[str, list[float]]:
        if not hashes:
            return {}
        placeholders = ",".join("?" for _ in hashes)
        rows = self._store.fetchall(
            f"""
            SELECT embed_text_hash, vector_json
            FROM embedding_cache
            WHERE model = ? AND embed_text_hash IN ({placeholders})
            """,
            (model, *hashes),
        )
        cached: dict[str, list[float]] = {}
        for row in rows:
            try:
                cached[str(row["embed_text_hash"])] = json.loads(row["vector_json"])
            except (TypeError, json.JSONDecodeError):
                continue
        return cached

    def set_embedding_cache(self, entries: list[tuple[str, str, list[float]]]) -> None:
        if not entries:
            return
        from app.config import settings

        with self._store.connection() as conn:
            for embed_hash, model, vector in entries:
                conn.execute(
                    """
                    INSERT INTO embedding_cache (embed_text_hash, model, vector_json)
                    VALUES (?, ?, ?)
                    ON CONFLICT(embed_text_hash) DO UPDATE SET
                        model = excluded.model,
                        vector_json = excluded.vector_json,
                        created_at = (datetime('now'))
                    """,
                    (embed_hash, model, json.dumps(vector)),
                )
            conn.execute(
                """
                DELETE FROM embedding_cache
                WHERE embed_text_hash IN (
                    SELECT embed_text_hash FROM embedding_cache
                    ORDER BY created_at DESC, embed_text_hash DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (max(0, settings.embedding_cache_max_entries),),
            )

    def get_summary_cache(self, hashes: list[str]) -> dict[str, str]:
        if not hashes:
            return {}
        placeholders = ",".join("?" for _ in hashes)
        rows = self._store.fetchall(
            f"""
            SELECT summary_hash, summary
            FROM summary_cache
            WHERE summary_hash IN ({placeholders})
            """,
            (*hashes,),
        )
        return {str(row["summary_hash"]): str(row["summary"]) for row in rows}

    def set_summary_cache(self, entries: list[tuple[str, str]]) -> None:
        if not entries:
            return
        from app.config import settings

        with self._store.connection() as conn:
            for summary_hash, summary in entries:
                conn.execute(
                    """
                    INSERT INTO summary_cache (summary_hash, summary)
                    VALUES (?, ?)
                    ON CONFLICT(summary_hash) DO UPDATE SET
                        summary = excluded.summary,
                        created_at = (datetime('now'))
                    """,
                    (summary_hash, summary),
                )
            conn.execute(
                """
                DELETE FROM summary_cache
                WHERE summary_hash IN (
                    SELECT summary_hash FROM summary_cache
                    ORDER BY created_at DESC, summary_hash DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (max(0, settings.summary_cache_max_entries),),
            )

    def get_project_idf(self, project_id: str) -> dict[str, float]:
        try:
            rows = self._store.fetchall(
                "SELECT term, idf FROM project_idf WHERE project_id = ?",
                (project_id,),
            )
        except Exception:
            # Table may not exist until schema migrate / first store init.
            return {}
        return {str(r["term"]): float(r["idf"]) for r in rows}

    def set_project_idf(self, project_id: str, idf: dict[str, float]) -> None:
        if not idf:
            return
        try:
            with self._store.connection() as conn:
                # Ensure table exists for older intelligence.db files.
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS project_idf (
                        project_id TEXT NOT NULL,
                        term TEXT NOT NULL,
                        idf REAL NOT NULL,
                        updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                        PRIMARY KEY (project_id, term)
                    )
                    """
                )
                conn.execute("DELETE FROM project_idf WHERE project_id = ?", (project_id,))
                for term, weight in idf.items():
                    conn.execute(
                        """
                        INSERT INTO project_idf (project_id, term, idf)
                        VALUES (?, ?, ?)
                        ON CONFLICT(project_id, term) DO UPDATE SET
                            idf = excluded.idf,
                            updated_at = datetime('now')
                        """,
                        (project_id, term, float(weight)),
                    )
        except Exception:
            return

    def path_exists(self, project_id: str, path: str) -> bool:
        needle = (path or "").replace("\\", "/").lstrip("./")
        if not needle:
            return False
        row = self._store.fetchone(
            """
            SELECT 1 FROM files
            WHERE project_id = ? AND status = 'active'
              AND (path = ? OR path LIKE ?)
            LIMIT 1
            """,
            (project_id, needle, f"%/{needle}"),
        )
        return row is not None

    def update_symbol_vector_state(
        self, project_id: str, symbol_id_value: str, *, embed_text_hash: str, status: str
    ) -> None:
        with self._store.connection() as conn:
            conn.execute(
                """
                UPDATE symbols
                SET vector_status = ?, embed_text_hash = ?, last_seen_at = ?
                WHERE project_id = ? AND symbol_id = ? AND status = 'active'
                """,
                (status, embed_text_hash, _now_iso(), project_id, symbol_id_value),
            )

    def update_symbol_vector_states(
        self, project_id: str, states: list[tuple[str, str, str]]
    ) -> None:
        if not states:
            return
        now = _now_iso()
        with self._store.connection() as conn:
            conn.executemany(
                """
                UPDATE symbols
                SET vector_status = ?, embed_text_hash = ?, last_seen_at = ?
                WHERE project_id = ? AND symbol_id = ? AND status = 'active'
                """,
                [
                    (status, embed_hash, now, project_id, symbol_id_value)
                    for symbol_id_value, embed_hash, status in states
                ],
            )

    def mark_symbol_vectors_pending(self, project_id: str, symbol_ids: list[str]) -> None:
        if not symbol_ids:
            return
        placeholders = ",".join("?" for _ in symbol_ids)
        with self._store.connection() as conn:
            conn.execute(
                f"""
                UPDATE symbols
                SET vector_status = 'pending', embed_text_hash = NULL, last_seen_at = ?
                WHERE project_id = ? AND status = 'active'
                  AND symbol_id IN ({placeholders})
                """,
                (_now_iso(), project_id, *symbol_ids),
            )

    def mark_chunk_vectors_pending(self, project_id: str, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        placeholders = ",".join("?" for _ in chunk_ids)
        with self._store.connection() as conn:
            conn.execute(
                f"""
                UPDATE code_chunks
                SET vector_status = 'pending', embed_text_hash = NULL, last_seen_at = ?
                WHERE project_id = ? AND status = 'active'
                  AND chunk_id IN ({placeholders})
                """,
                (_now_iso(), project_id, *chunk_ids),
            )

    def update_chunk_vector_state(
        self, project_id: str, chunk_id_value: str, *, embed_text_hash: str, status: str
    ) -> None:
        with self._store.connection() as conn:
            conn.execute(
                """
                UPDATE code_chunks
                SET vector_status = ?, embed_text_hash = ?, last_seen_at = ?
                WHERE project_id = ? AND chunk_id = ? AND status = 'active'
                """,
                (status, embed_text_hash, _now_iso(), project_id, chunk_id_value),
            )

    def update_chunk_vector_states(
        self, project_id: str, states: list[tuple[str, str, str]]
    ) -> None:
        if not states:
            return
        now = _now_iso()
        with self._store.connection() as conn:
            conn.executemany(
                """
                UPDATE code_chunks
                SET vector_status = ?, embed_text_hash = ?, last_seen_at = ?
                WHERE project_id = ? AND chunk_id = ? AND status = 'active'
                """,
                [
                    (status, embed_hash, now, project_id, chunk_id_value)
                    for chunk_id_value, embed_hash, status in states
                ],
            )

    def hard_delete_tombstones(self, project_id: str, older_than_days: int = 7) -> None:
        with self._store.connection() as conn:
            if older_than_days <= 0:
                conn.execute(
                    "DELETE FROM code_chunks WHERE project_id = ? AND status = 'tombstoned'",
                    (project_id,),
                )
                conn.execute(
                    "DELETE FROM symbols WHERE project_id = ? AND status = 'tombstoned'",
                    (project_id,),
                )
                conn.execute(
                    "DELETE FROM files WHERE project_id = ? AND status = 'tombstoned'",
                    (project_id,),
                )
                conn.execute(
                    "DELETE FROM symbol_edges WHERE project_id = ? AND status = 'tombstoned'",
                    (project_id,),
                )
                return
            cutoff = datetime.now(UTC).timestamp() - (older_than_days * 86400)
            cutoff_iso = datetime.fromtimestamp(cutoff, tz=UTC).isoformat()
            conn.execute(
                """
                DELETE FROM code_chunks
                WHERE project_id = ? AND status = 'tombstoned' AND last_seen_at < ?
                """,
                (project_id, cutoff_iso),
            )
            conn.execute(
                """
                DELETE FROM symbols
                WHERE project_id = ? AND status = 'tombstoned' AND last_seen_at < ?
                """,
                (project_id, cutoff_iso),
            )
            conn.execute(
                """
                DELETE FROM files
                WHERE project_id = ? AND status = 'tombstoned' AND last_seen_at < ?
                """,
                (project_id, cutoff_iso),
            )
            conn.execute(
                """
                DELETE FROM symbol_edges
                WHERE project_id = ? AND status = 'tombstoned'
                """,
                (project_id,),
            )

    def list_active_symbols(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT symbol_id, qualified_name, name, kind, file_path, community_id
            FROM symbols WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

    def list_active_symbols_detailed(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT symbol_id, qualified_name, name, kind, file_path, community_id,
                   start_line, end_line, signature, signature_hash, docstring, summary, body_snippet,
                   embed_text_hash, vector_status, summary_status
            FROM symbols WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

    def list_symbols_by_ids(self, project_id: str, symbol_ids: list[str]) -> list[dict[str, Any]]:
        if not symbol_ids:
            return []
        placeholders = ",".join("?" for _ in symbol_ids)
        rows = self._store.fetchall(
            f"""
            SELECT symbol_id, qualified_name, name, kind, file_path, community_id,
                   start_line, end_line, signature, signature_hash, docstring, summary, body_snippet,
                   embed_text_hash, vector_status, summary_status
            FROM symbols WHERE project_id = ? AND status = 'active'
              AND symbol_id IN ({placeholders})
            """,
            (project_id, *symbol_ids),
        )
        return [dict(r) for r in rows]

    def list_active_code_chunks(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT chunk_id, file_path, symbol_id, chunk_index, kind, language, source_stream,
                   start_line, end_line, content_hash, text, index_generation,
                   embed_text_hash, vector_status, model_context, context_status, context_hash
            FROM code_chunks
            WHERE project_id = ? AND status = 'active'
            ORDER BY file_path, chunk_index
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

    def list_ready_symbol_ids(self, project_id: str) -> list[str]:
        rows = self._store.fetchall(
            """
            SELECT symbol_id FROM symbols
            WHERE project_id = ? AND status = 'active' AND vector_status = 'ready'
            """,
            (project_id,),
        )
        return [str(r["symbol_id"]) for r in rows]

    def list_ready_chunk_ids(self, project_id: str) -> list[str]:
        rows = self._store.fetchall(
            """
            SELECT chunk_id FROM code_chunks
            WHERE project_id = ? AND status = 'active' AND vector_status = 'ready'
            """,
            (project_id,),
        )
        return [str(r["chunk_id"]) for r in rows]

    def list_chunk_ids_for_paths(self, project_id: str, paths: list[str]) -> list[str]:
        if not paths:
            return []
        placeholders = ",".join("?" for _ in paths)
        rows = self._store.fetchall(
            f"""
            SELECT chunk_id FROM code_chunks
            WHERE project_id = ? AND status = 'active' AND file_path IN ({placeholders})
            """,
            (project_id, *paths),
        )
        return [str(r["chunk_id"]) for r in rows]

    def list_chunks_by_ids(self, project_id: str, chunk_ids: list[str]) -> list[dict[str, Any]]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" for _ in chunk_ids)
        rows = self._store.fetchall(
            f"""
            SELECT chunk_id, file_path, symbol_id, chunk_index, kind, language, source_stream,
                   start_line, end_line, content_hash, text, index_generation,
                   embed_text_hash, vector_status, model_context, context_status, context_hash
            FROM code_chunks
            WHERE project_id = ? AND status = 'active'
              AND chunk_id IN ({placeholders})
            """,
            (project_id, *chunk_ids),
        )
        return [dict(r) for r in rows]

    def get_chunk(self, project_id: str, chunk_id_value: str) -> dict[str, Any] | None:
        row = self._store.fetchone(
            """
            SELECT chunk_id, file_path, symbol_id, chunk_index, kind, language, source_stream,
                   start_line, end_line, content_hash, text, index_generation,
                   embed_text_hash, vector_status, evidence_id, evidence_json,
                   model_context, context_status, context_hash
            FROM code_chunks
            WHERE project_id = ? AND status = 'active' AND chunk_id = ?
            """,
            (project_id, chunk_id_value),
        )
        if row is None:
            return None
        result = dict(row)
        if result.get("evidence_json"):
            try:
                result["evidence_json"] = json.loads(result["evidence_json"])
            except json.JSONDecodeError:
                result["evidence_json"] = None
        return result

    def list_chunk_context_file_paths(self, project_id: str) -> list[str]:
        rows = self._store.fetchall(
            """
            SELECT DISTINCT file_path
            FROM code_chunks
            WHERE project_id = ? AND status = 'active'
              AND COALESCE(context_status, 'pending') IN ('pending', 'failed')
            ORDER BY file_path
            """,
            (project_id,),
        )
        return [str(r["file_path"]) for r in rows]

    def list_chunks_for_file_path(self, project_id: str, file_path: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT chunk_id, file_path, symbol_id, chunk_index, kind, language, source_stream,
                   start_line, end_line, content_hash, text, index_generation,
                   embed_text_hash, vector_status, model_context, context_status, context_hash
            FROM code_chunks
            WHERE project_id = ? AND status = 'active' AND file_path = ?
            ORDER BY chunk_index, start_line
            """,
            (project_id, file_path),
        )
        return [dict(r) for r in rows]

    def update_chunk_context_batch(
        self,
        project_id: str,
        updates: list[tuple[str, str, str, str]],
    ) -> None:
        """Update model_context; each row is (chunk_id, model_context, context_hash, fts_text)."""
        if not updates:
            return
        with self._store.connection() as conn:
            for chunk_id, model_context, context_hash, fts_text in updates:
                conn.execute(
                    """
                    UPDATE code_chunks
                    SET model_context = ?, context_status = 'ready', context_hash = ?,
                        vector_status = 'pending', embed_text_hash = NULL
                    WHERE project_id = ? AND chunk_id = ?
                    """,
                    (model_context, context_hash, project_id, chunk_id),
                )
                conn.execute("DELETE FROM code_chunks_fts WHERE chunk_id = ?", (chunk_id,))
                conn.execute(
                    """
                    INSERT INTO code_chunks_fts (chunk_id, file_path, text)
                    SELECT chunk_id, file_path, ?
                    FROM code_chunks WHERE project_id = ? AND chunk_id = ?
                    """,
                    (fts_text, project_id, chunk_id),
                )

    def mark_chunk_context_skipped(self, project_id: str, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        placeholders = ",".join("?" for _ in chunk_ids)
        self._store.execute(
            f"""
            UPDATE code_chunks
            SET context_status = 'skipped'
            WHERE project_id = ? AND chunk_id IN ({placeholders})
            """,
            (project_id, *chunk_ids),
        )

    def mark_chunk_context_failed(self, project_id: str, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        placeholders = ",".join("?" for _ in chunk_ids)
        self._store.execute(
            f"""
            UPDATE code_chunks
            SET context_status = 'failed'
            WHERE project_id = ? AND chunk_id IN ({placeholders})
            """,
            (project_id, *chunk_ids),
        )

    def reset_chunk_contexts_for_reenrich(self, project_id: str) -> int:
        """Mark all active chunks for contextual re-enrichment + vector re-embed."""
        with self._store.connection() as conn:
            cur = conn.execute(
                """
                UPDATE code_chunks
                SET context_status = 'pending',
                    model_context = NULL,
                    context_hash = NULL,
                    vector_status = 'pending',
                    embed_text_hash = NULL
                WHERE project_id = ? AND status = 'active'
                """,
                (project_id,),
            )
            return int(cur.rowcount or 0)

    def reset_chunk_contexts_for_files(
        self, project_id: str, file_paths: list[str]
    ) -> int:
        """Reset context + embed state only for chunks in the given files."""
        if not file_paths:
            return 0
        placeholders = ",".join("?" for _ in file_paths)
        with self._store.connection() as conn:
            cur = conn.execute(
                f"""
                UPDATE code_chunks
                SET context_status = 'pending',
                    model_context = NULL,
                    context_hash = NULL,
                    vector_status = 'pending',
                    embed_text_hash = NULL
                WHERE project_id = ? AND status = 'active'
                  AND file_path IN ({placeholders})
                """,
                (project_id, *file_paths),
            )
            return int(cur.rowcount or 0)

    def count_semantic_lag(self, project_id: str) -> int:
        with self._store.connection() as conn:
            symbol_pending = conn.execute(
                """
                SELECT COUNT(*) FROM symbols
                WHERE project_id = ? AND status = 'active'
                  AND vector_status != 'ready'
                """,
                (project_id,),
            ).fetchone()[0]
            chunk_pending = conn.execute(
                """
                SELECT COUNT(*) FROM code_chunks
                WHERE project_id = ? AND status = 'active'
                  AND (
                    vector_status != 'ready'
                    OR COALESCE(context_status, 'pending') IN ('pending', 'failed')
                  )
                """,
                (project_id,),
            ).fetchone()[0]
        return int(symbol_pending or 0) + int(chunk_pending or 0)

    def list_tombstoned_symbol_ids(self, project_id: str) -> list[str]:
        rows = self._store.fetchall(
            "SELECT symbol_id FROM symbols WHERE project_id = ? AND status = 'tombstoned'",
            (project_id,),
        )
        return [str(r["symbol_id"]) for r in rows]

    def list_import_edges(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT e.to_qualified_name, s.file_path
            FROM symbol_edges e
            JOIN symbols s ON s.symbol_id = e.from_symbol_id
            WHERE e.project_id = ? AND e.status = 'active' AND e.edge_type = 'imports'
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

    def upsert_edges(self, project_id: str, edges: list[dict[str, Any]]) -> None:
        with self._store.connection() as conn:
            for edge in edges:
                eid = edge.get("edge_id") or edge_id(
                    edge["from_symbol_id"],
                    edge.get("to_symbol_id") or edge.get("to_qualified_name", ""),
                    edge["edge_type"],
                )
                conn.execute(
                    """
                    INSERT INTO symbol_edges (
                        edge_id, project_id, from_symbol_id, to_symbol_id,
                        to_qualified_name, edge_type, confidence, confidence_label, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
                    ON CONFLICT(edge_id) DO UPDATE SET
                        to_symbol_id = excluded.to_symbol_id,
                        confidence = excluded.confidence,
                        confidence_label = excluded.confidence_label,
                        status = 'active'
                    """,
                    (
                        eid,
                        project_id,
                        edge["from_symbol_id"],
                        edge.get("to_symbol_id"),
                        edge.get("to_qualified_name"),
                        edge["edge_type"],
                        edge.get("confidence", 0.8),
                        edge.get("confidence_label", "inferred"),
                    ),
                )

    def list_active_edges(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT edge_id, from_symbol_id, to_symbol_id, to_qualified_name,
                   edge_type, confidence, confidence_label
            FROM symbol_edges
            WHERE project_id = ? AND status = 'active' AND to_symbol_id IS NOT NULL
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

    def replace_precise_index(
        self,
        *,
        project_id: str,
        index_generation: int,
        precise_symbols: list[dict[str, Any]],
        precise_occurrences: list[dict[str, Any]],
    ) -> None:
        """Atomically replace first-class SCIP precise rows for a project."""
        from app.intelligence.hashing import sha256_text

        now = _now_iso()
        with self._store.connection() as conn:
            conn.execute(
                "UPDATE precise_symbols SET status = 'tombstoned' WHERE project_id = ? AND status = 'active'",
                (project_id,),
            )
            conn.execute(
                "UPDATE precise_occurrences SET status = 'tombstoned' "
                "WHERE project_id = ? AND status = 'active'",
                (project_id,),
            )
            for row in precise_symbols:
                scip_symbol = str(row.get("scip_symbol") or "").strip()
                if not scip_symbol:
                    continue
                precise_id = sha256_text(f"{project_id}|precise|{scip_symbol}")
                conn.execute(
                    """
                    INSERT INTO precise_symbols (
                        precise_id, project_id, scip_symbol, display_name, kind,
                        package_name, file_path, start_line, end_line,
                        mapped_symbol_id, tool_name, status, index_generation, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(precise_id) DO UPDATE SET
                        display_name = excluded.display_name,
                        kind = excluded.kind,
                        package_name = excluded.package_name,
                        file_path = excluded.file_path,
                        start_line = excluded.start_line,
                        end_line = excluded.end_line,
                        mapped_symbol_id = excluded.mapped_symbol_id,
                        tool_name = excluded.tool_name,
                        status = 'active',
                        index_generation = excluded.index_generation,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        precise_id,
                        project_id,
                        scip_symbol,
                        row.get("display_name"),
                        row.get("kind"),
                        row.get("package_name"),
                        row.get("file_path"),
                        row.get("start_line"),
                        row.get("end_line"),
                        row.get("mapped_symbol_id"),
                        row.get("tool_name"),
                        index_generation,
                        now,
                    ),
                )
            for row in precise_occurrences:
                scip_symbol = str(row.get("scip_symbol") or "").strip()
                file_path = str(row.get("file_path") or "").strip()
                start_line = int(row.get("start_line") or 0)
                if not scip_symbol or not file_path or start_line <= 0:
                    continue
                end_line = int(row.get("end_line") or start_line)
                roles = int(row.get("roles") or 0)
                is_def = 1 if row.get("is_definition") else 0
                occurrence_id = sha256_text(
                    f"{project_id}|occ|{scip_symbol}|{file_path}|{start_line}|{end_line}|{roles}"
                )
                conn.execute(
                    """
                    INSERT INTO precise_occurrences (
                        occurrence_id, project_id, scip_symbol, file_path,
                        start_line, end_line, roles, is_definition,
                        status, index_generation, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(occurrence_id) DO UPDATE SET
                        status = 'active',
                        index_generation = excluded.index_generation,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        occurrence_id,
                        project_id,
                        scip_symbol,
                        file_path,
                        start_line,
                        end_line,
                        roles,
                        is_def,
                        index_generation,
                        now,
                    ),
                )

    def list_precise_symbols(self, project_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT precise_id, scip_symbol, display_name, kind, package_name,
                   file_path, start_line, end_line, mapped_symbol_id, tool_name
            FROM precise_symbols
            WHERE project_id = ? AND status = 'active'
            ORDER BY file_path, start_line
            LIMIT ?
            """,
            (project_id, limit),
        )
        return [dict(r) for r in rows]

    def list_precise_occurrences(
        self,
        project_id: str,
        *,
        scip_symbol: str | None = None,
        file_path: str | None = None,
        definitions_only: bool = False,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses = ["project_id = ?", "status = 'active'"]
        params: list[Any] = [project_id]
        if scip_symbol:
            clauses.append("scip_symbol = ?")
            params.append(scip_symbol)
        if file_path:
            clauses.append("file_path = ?")
            params.append(file_path)
        if definitions_only:
            clauses.append("is_definition = 1")
        params.append(limit)
        rows = self._store.fetchall(
            f"""
            SELECT occurrence_id, scip_symbol, file_path, start_line, end_line,
                   roles, is_definition
            FROM precise_occurrences
            WHERE {' AND '.join(clauses)}
            ORDER BY file_path, start_line
            LIMIT ?
            """,
            tuple(params),
        )
        return [dict(r) for r in rows]

    def count_precise_coverage(self, project_id: str) -> dict[str, int]:
        sym = self._store.fetchone(
            "SELECT COUNT(*) AS c FROM precise_symbols WHERE project_id = ? AND status = 'active'",
            (project_id,),
        )
        occ = self._store.fetchone(
            "SELECT COUNT(*) AS c FROM precise_occurrences WHERE project_id = ? AND status = 'active'",
            (project_id,),
        )
        mapped = self._store.fetchone(
            "SELECT COUNT(*) AS c FROM precise_symbols "
            "WHERE project_id = ? AND status = 'active' AND mapped_symbol_id IS NOT NULL",
            (project_id,),
        )
        return {
            "precise_symbol_count": int(sym["c"] if sym else 0),
            "precise_occurrence_count": int(occ["c"] if occ else 0),
            "mapped_precise_symbol_count": int(mapped["c"] if mapped else 0),
        }

    def update_communities(self, project_id: str, communities: dict[str, int]) -> None:
        with self._store.connection() as conn:
            for symbol_id_value, community_id in communities.items():
                conn.execute(
                    """
                    UPDATE symbols SET community_id = ?, last_seen_at = ?
                    WHERE project_id = ? AND symbol_id = ? AND status = 'active'
                    """,
                    (community_id, _now_iso(), project_id, symbol_id_value),
                )

    def save_insights(self, project_id: str, insights: dict[str, Any]) -> None:
        import json

        with self._store.connection() as conn:
            conn.execute(
                """
                INSERT INTO graph_insights (
                    project_id, god_nodes_json, surprising_json, questions_json,
                    communities_json, graph_diff_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    god_nodes_json = excluded.god_nodes_json,
                    surprising_json = excluded.surprising_json,
                    questions_json = excluded.questions_json,
                    communities_json = excluded.communities_json,
                    graph_diff_json = excluded.graph_diff_json,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    json.dumps(insights.get("god_nodes", [])),
                    json.dumps(insights.get("surprising_connections", [])),
                    json.dumps(insights.get("suggested_questions", [])),
                    json.dumps(insights.get("communities", [])),
                    json.dumps(insights.get("graph_diff")),
                    _now_iso(),
                ),
            )

    def get_insights(self, project_id: str) -> dict[str, Any] | None:
        import json

        row = self._store.fetchone(
            "SELECT * FROM graph_insights WHERE project_id = ?",
            (project_id,),
        )
        if row is None:
            return None
        data = dict(row)
        return {
            "god_nodes": json.loads(data.get("god_nodes_json") or "[]"),
            "surprising_connections": json.loads(data.get("surprising_json") or "[]"),
            "suggested_questions": json.loads(data.get("questions_json") or "[]"),
            "communities": json.loads(data.get("communities_json") or "[]"),
            "graph_diff": json.loads(data["graph_diff_json"]) if data.get("graph_diff_json") else None,
            "updated_at": data.get("updated_at"),
        }

    def save_snapshot(
        self,
        project_id: str,
        batch_seq: int,
        symbols: list[dict[str, Any]],
        edges: list[dict[str, Any]],
    ) -> None:
        import json

        slim_symbols = [
            {"symbol_id": s["symbol_id"], "qualified_name": s.get("qualified_name"), "file_path": s.get("file_path")}
            for s in symbols
        ]
        slim_edges = [
            {
                "from_symbol_id": e["from_symbol_id"],
                "to_symbol_id": e.get("to_symbol_id"),
                "to_qualified_name": e.get("to_qualified_name"),
                "edge_type": e.get("edge_type"),
            }
            for e in edges
        ]
        with self._store.connection() as conn:
            conn.execute(
                """
                INSERT INTO graph_snapshots (project_id, batch_seq, symbols_json, edges_json, captured_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, batch_seq) DO UPDATE SET
                    symbols_json = excluded.symbols_json,
                    edges_json = excluded.edges_json,
                    captured_at = excluded.captured_at
                """,
                (project_id, batch_seq, json.dumps(slim_symbols), json.dumps(slim_edges), _now_iso()),
            )
            conn.execute(
                """
                DELETE FROM graph_snapshots
                WHERE project_id = ? AND batch_seq NOT IN (
                    SELECT batch_seq FROM graph_snapshots
                    WHERE project_id = ? ORDER BY batch_seq DESC LIMIT 5
                )
                """,
                (project_id, project_id),
            )

    def get_latest_snapshot(self, project_id: str) -> dict[str, Any] | None:
        import json

        row = self._store.fetchone(
            """
            SELECT symbols_json, edges_json FROM graph_snapshots
            WHERE project_id = ?
            ORDER BY batch_seq DESC LIMIT 1
            """,
            (project_id,),
        )
        if row is None:
            return None
        return {
            "symbols": json.loads(row["symbols_json"]),
            "edges": json.loads(row["edges_json"]),
        }

    def list_file_provenance(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT path, content_hash, source_stream, remote_hash, local_hash
            FROM files
            WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        return [dict(row) for row in rows]

    def list_files(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._store.fetchall(
            """
            SELECT path, language, domain, source_stream
            FROM files
            WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        return [dict(row) for row in rows]

    def list_remote_hashes(self, project_id: str) -> dict[str, str]:
        rows = self._store.fetchall(
            """
            SELECT path, remote_hash, content_hash
            FROM files
            WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        result: dict[str, str] = {}
        for row in rows:
            result[row["path"]] = row["remote_hash"] or row["content_hash"]
        return result

    def clear_local_overrides(self, project_id: str, paths: list[str]) -> None:
        if not paths:
            return
        placeholders = ",".join("?" for _ in paths)
        with self._store.connection() as conn:
            conn.execute(
                f"""
                UPDATE files
                SET local_hash = NULL,
                    content_hash = COALESCE(remote_hash, content_hash),
                    source_stream = 'remote',
                    last_seen_at = ?
                WHERE project_id = ? AND path IN ({placeholders})
                """,
                (_now_iso(), project_id, *paths),
            )

    def tombstone_symbols_for_path(
        self,
        project_id: str,
        path: str,
        *,
        keep_stream: str,
    ) -> None:
        with self._store.connection() as conn:
            if keep_stream == "local":
                conn.execute(
                    """
                    UPDATE symbols SET status = ?, last_seen_at = ?
                    WHERE project_id = ? AND file_path = ? AND status = 'active'
                      AND symbol_id IN (
                        SELECT symbol_id FROM symbols
                        WHERE project_id = ? AND file_path = ?
                          AND index_generation <= (
                            SELECT COALESCE(MAX(index_generation), 0) FROM symbols
                            WHERE project_id = ? AND file_path = ?
                          )
                      )
                    """,
                    (RecordStatus.TOMBSTONED, _now_iso(), project_id, path, project_id, path, project_id, path),
                )
            conn.execute(
                "DELETE FROM symbols_fts WHERE symbol_id IN (SELECT symbol_id FROM symbols WHERE project_id = ? AND file_path = ? AND status = ?)",
                (project_id, path, RecordStatus.TOMBSTONED),
            )


def qdrant_point_id(symbol_id_hex: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, symbol_id_hex))
