from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.enums import RecordStatus
from app.intelligence.hashing import edge_id, file_id, symbol_id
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

    def get_project_index(self, project_id: str) -> dict[str, Any] | None:
        row = self._store.fetchone(
            "SELECT * FROM project_index WHERE project_id = ?",
            (project_id,),
        )
        return dict(row) if row else None

    def is_batch_applied(self, project_id: str, batch_seq: int) -> bool:
        row = self._store.fetchone(
            "SELECT 1 FROM sync_batches WHERE project_id = ? AND batch_seq = ?",
            (project_id, batch_seq),
        )
        return row is not None

    def get_last_batch_seq(self, project_id: str) -> int:
        row = self.get_project_index(project_id)
        if row is None:
            return 0
        return int(row.get("last_batch_seq") or 0)

    def delete_project_data(self, project_id: str) -> None:
        with self._store.connection() as conn:
            conn.execute("DELETE FROM sync_batches WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM graph_insights WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM graph_snapshots WHERE project_id = ?", (project_id,))
            conn.execute(
                "DELETE FROM symbols_fts WHERE symbol_id IN (SELECT symbol_id FROM symbols WHERE project_id = ?)",
                (project_id,),
            )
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
    ) -> tuple[int, int]:
        if self.is_batch_applied(project_id, batch_seq):
            existing = self.get_project_index(project_id)
            return (
                int(existing["file_count"]) if existing else 0,
                int(existing["symbol_count"]) if existing else 0,
            )

        last_seq = self.get_last_batch_seq(project_id)
        if batch_seq <= last_seq:
            existing = self.get_project_index(project_id)
            return (
                int(existing["file_count"]) if existing else 0,
                int(existing["symbol_count"]) if existing else 0,
            )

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
                        file_id, project_id, path, content_hash, language, domain,
                        source_stream, remote_hash, local_hash, status, index_generation, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(project_id, path) DO UPDATE SET
                        content_hash = excluded.content_hash,
                        language = excluded.language,
                        domain = excluded.domain,
                        source_stream = excluded.source_stream,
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
                conn.execute(
                    """
                    INSERT INTO symbols (
                        symbol_id, project_id, file_id, file_path, kind, name, qualified_name,
                        start_line, end_line, signature, docstring, signature_hash, summary,
                        status, index_generation, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(symbol_id) DO UPDATE SET
                        file_id = excluded.file_id,
                        file_path = excluded.file_path,
                        kind = excluded.kind,
                        name = excluded.name,
                        qualified_name = excluded.qualified_name,
                        start_line = excluded.start_line,
                        end_line = excluded.end_line,
                        signature = excluded.signature,
                        docstring = excluded.docstring,
                        signature_hash = excluded.signature_hash,
                        summary = COALESCE(excluded.summary, symbols.summary),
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
                        sym["start_line"],
                        sym["end_line"],
                        sym.get("signature"),
                        sym.get("docstring"),
                        sym["signature_hash"],
                        sym.get("summary"),
                        index_generation,
                        _now_iso(),
                    ),
                )
                conn.execute("DELETE FROM symbols_fts WHERE symbol_id = ?", (sid,))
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
                        sym.get("summary") or "",
                    ),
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

            file_count = conn.execute(
                "SELECT COUNT(*) FROM files WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchone()[0]
            symbol_count = conn.execute(
                "SELECT COUNT(*) FROM symbols WHERE project_id = ? AND status = 'active'",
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
                "INSERT INTO sync_batches (project_id, batch_seq) VALUES (?, ?)",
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

    def resolve_symbol_at_line(self, project_id: str, path: str, line: int) -> dict[str, Any] | None:
        row = self._store.fetchone(
            """
            SELECT * FROM symbols
            WHERE project_id = ? AND file_path = ? AND status = 'active'
              AND start_line <= ? AND end_line >= ?
            ORDER BY (end_line - start_line) ASC
            LIMIT 1
            """,
            (project_id, path, line, line),
        )
        return dict(row) if row else None

    def get_symbol(self, project_id: str, symbol_id_value: str) -> dict[str, Any] | None:
        row = self._store.fetchone(
            """
            SELECT * FROM symbols
            WHERE project_id = ? AND symbol_id = ? AND status = 'active'
            """,
            (project_id, symbol_id_value),
        )
        return dict(row) if row else None

    def search_fts(self, project_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        safe_query = _sanitize_fts_query(query)
        rows = self._store.fetchall(
            """
            SELECT s.*, bm25(symbols_fts) AS score
            FROM symbols_fts
            JOIN symbols s ON s.symbol_id = symbols_fts.symbol_id
            WHERE symbols_fts MATCH ? AND s.project_id = ? AND s.status = 'active'
            ORDER BY score
            LIMIT ?
            """,
            (safe_query, project_id, limit),
        )
        return [dict(r) for r in rows]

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
                UPDATE symbols SET summary = ?, last_seen_at = ?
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

    def hard_delete_tombstones(self, project_id: str, older_than_days: int = 7) -> None:
        with self._store.connection() as conn:
            if older_than_days <= 0:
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
                   start_line, end_line, signature, signature_hash
            FROM symbols WHERE project_id = ? AND status = 'active'
            """,
            (project_id,),
        )
        return [dict(r) for r in rows]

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
