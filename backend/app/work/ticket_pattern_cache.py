"""Project-level cache of ticket-query → code-target patterns learned from feedback."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from app.intelligence.store import IntelligenceStore

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "to",
        "for",
        "in",
        "on",
        "with",
        "fix",
        "add",
        "update",
        "implement",
        "bug",
        "ticket",
        "issue",
    }
)


def normalize_query_text(text: str) -> str:
    tokens = re.findall(r"[a-z0-9_./-]+", (text or "").lower())
    kept = sorted({t for t in tokens if t not in _STOPWORDS and len(t) > 2})
    return " ".join(kept[:40])


def pattern_hash(query_text: str) -> str:
    normalized = normalize_query_text(query_text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


class TicketPatternCache:
    def __init__(self, store: IntelligenceStore) -> None:
        self._store = store
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        self._store.execute(
            """
            CREATE TABLE IF NOT EXISTS ticket_code_patterns (
                project_id TEXT NOT NULL,
                pattern_hash TEXT NOT NULL,
                normalized_text TEXT NOT NULL DEFAULT '',
                to_target_type TEXT NOT NULL,
                to_target_id TEXT NOT NULL,
                confidence REAL NOT NULL,
                source TEXT,
                hit_count INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, pattern_hash, to_target_type, to_target_id)
            )
            """
        )
        cols = {
            row[1]
            for row in self._store.fetchall("PRAGMA table_info(ticket_code_patterns)")
        }
        if "normalized_text" not in cols:
            self._store.execute(
                "ALTER TABLE ticket_code_patterns ADD COLUMN normalized_text TEXT NOT NULL DEFAULT ''"
            )
        self._store.execute(
            "CREATE INDEX IF NOT EXISTS idx_ticket_patterns_project "
            "ON ticket_code_patterns(project_id, pattern_hash)"
        )

    def record_targets(
        self,
        project_id: str,
        query_text: str,
        targets: list[dict[str, Any]],
        *,
        source: str = "historical_ticket",
    ) -> None:
        if not query_text.strip() or not targets:
            return
        normalized = normalize_query_text(query_text)
        phash = pattern_hash(query_text)
        now = datetime.now(UTC).isoformat()
        for target in targets[:12]:
            target_type = target.get("to_target_type")
            target_id = target.get("to_target_id") or target.get("symbol_id") or target.get("file_path")
            if not target_type or not target_id:
                continue
            confidence = float(target.get("confidence") or 0.5)
            self._store.execute(
                """
                INSERT INTO ticket_code_patterns
                (project_id, pattern_hash, normalized_text, to_target_type, to_target_id,
                 confidence, source, hit_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(project_id, pattern_hash, to_target_type, to_target_id) DO UPDATE SET
                    confidence = MAX(ticket_code_patterns.confidence, excluded.confidence),
                    hit_count = ticket_code_patterns.hit_count + 1,
                    source = excluded.source,
                    normalized_text = excluded.normalized_text,
                    updated_at = excluded.updated_at
                """,
                (project_id, phash, normalized, target_type, str(target_id), confidence, source, now),
            )

    def lookup(
        self,
        project_id: str,
        query_text: str,
        *,
        limit: int = 8,
        min_confidence: float = 0.55,
    ) -> list[dict[str, Any]]:
        if not query_text.strip():
            return []
        phash = pattern_hash(query_text)
        rows = self._store.fetchall(
            """
            SELECT to_target_type, to_target_id, confidence, source, hit_count
            FROM ticket_code_patterns
            WHERE project_id = ? AND pattern_hash = ? AND confidence >= ?
            ORDER BY confidence DESC, hit_count DESC
            LIMIT ?
            """,
            (project_id, phash, min_confidence, limit),
        )
        if rows:
            return [dict(row) for row in rows]

        query_tokens = set(normalize_query_text(query_text).split())
        if len(query_tokens) < 2:
            return []

        all_rows = self._store.fetchall(
            """
            SELECT normalized_text, to_target_type, to_target_id, confidence, source, hit_count
            FROM ticket_code_patterns
            WHERE project_id = ? AND confidence >= ?
            """,
            (project_id, min_confidence),
        )
        scored: list[tuple[float, dict[str, Any]]] = []
        seen: set[str] = set()
        for row in all_rows:
            row_tokens = set(str(row["normalized_text"] or "").split())
            if not row_tokens:
                continue
            overlap = len(query_tokens & row_tokens)
            if overlap < 2:
                continue
            jaccard = overlap / len(query_tokens | row_tokens)
            if jaccard < 0.45:
                continue
            key = f"{row['to_target_type']}:{row['to_target_id']}"
            if key in seen:
                continue
            seen.add(key)
            score = float(row["confidence"]) * (0.6 + jaccard * 0.4)
            scored.append((score, dict(row)))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]
