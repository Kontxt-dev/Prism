"""Canonical evidence contract shared by retrieval, packing, verification, and UI."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class EvidenceSpan:
    """Immutable, addressable code span used across the answer pipeline."""

    evidence_id: str
    path: str
    start_line: int
    end_line: int
    text: str
    source_hash: str
    repository_id: str | None = None
    project_id: str | None = None
    snapshot_id: str | None = None
    commit_sha: str | None = None
    index_generation: int | None = None
    language: str | None = None
    symbol_id: str | None = None
    qualified_name: str | None = None
    start_byte: int | None = None
    end_byte: int | None = None
    authorized: bool = True
    capability_tier: str | None = None  # precise|structural|document|unsupported
    match_channels: list[str] = field(default_factory=list)
    channel_scores: dict[str, float] = field(default_factory=dict)
    score: float | None = None
    rerank_score: float | None = None
    summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_hit(self) -> dict[str, Any]:
        """Normalize to the search-hit shape used by packers and assemblers."""
        return {
            "evidence_id": self.evidence_id,
            "file_path": self.path,
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "chunk_start_line": self.start_line,
            "chunk_end_line": self.end_line,
            "text": self.text,
            "preview": self.summary or self.text[:240],
            "chunk_text": self.text,
            "body_snippet": self.text,
            "code": self.text,
            "source_hash": self.source_hash,
            "project_id": self.project_id or self.repository_id,
            "repository_id": self.repository_id or self.project_id,
            "snapshot_id": self.snapshot_id,
            "commit_sha": self.commit_sha,
            "index_generation": self.index_generation,
            "language": self.language,
            "symbol_id": self.symbol_id,
            "qualified_name": self.qualified_name or self.path,
            "authorized": self.authorized,
            "capability_tier": self.capability_tier,
            "match_channels": list(self.match_channels),
            "channel_scores": dict(self.channel_scores),
            "score": self.score,
            "rerank_score": self.rerank_score,
            "summary": self.summary,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
        }


def make_evidence_id(path: str, start: int, end: int, text: str) -> str:
    digest = hashlib.sha256(f"{path}:{start}:{end}:{text}".encode()).hexdigest()[:16]
    return f"e_{digest}"


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extract_text(row: dict[str, Any]) -> str:
    for key in ("text", "chunk_text", "body_snippet", "code", "preview", "body", "summary"):
        value = row.get(key)
        if value:
            return str(value)
    return ""


def normalize_hit(row: dict[str, Any]) -> dict[str, Any]:
    """Ensure a retrieval hit exposes the canonical content fields."""
    out = dict(row)
    text = _extract_text(out)
    path = str(out.get("file_path") or out.get("path") or "unknown")
    start = int(
        out.get("start_line")
        or out.get("chunk_start_line")
        or out.get("line")
        or 1
    )
    end = int(out.get("end_line") or out.get("chunk_end_line") or start)
    eid = str(out.get("evidence_id") or make_evidence_id(path, start, end, text))
    out["evidence_id"] = eid
    out["file_path"] = path
    out["path"] = path
    out["start_line"] = start
    out["end_line"] = end
    out["chunk_start_line"] = out.get("chunk_start_line") or start
    out["chunk_end_line"] = out.get("chunk_end_line") or end
    out["text"] = text
    out["chunk_text"] = out.get("chunk_text") or text
    out["body_snippet"] = out.get("body_snippet") or text
    out["code"] = out.get("code") or text
    out["preview"] = out.get("preview") or text[:240]
    out["source_hash"] = str(out.get("source_hash") or source_hash(text))
    out["match_channels"] = list(out.get("match_channels") or [])
    out["channel_scores"] = dict(out.get("channel_scores") or {})
    return out


def evidence_from_hit(row: dict[str, Any]) -> EvidenceSpan:
    hit = normalize_hit(row)
    return EvidenceSpan(
        evidence_id=str(hit["evidence_id"]),
        path=str(hit["file_path"]),
        start_line=int(hit["start_line"]),
        end_line=int(hit["end_line"]),
        text=str(hit["text"]),
        source_hash=str(hit["source_hash"]),
        repository_id=str(hit.get("repository_id") or hit.get("project_id") or "") or None,
        project_id=str(hit.get("project_id") or hit.get("repository_id") or "") or None,
        snapshot_id=hit.get("snapshot_id"),
        commit_sha=hit.get("commit_sha"),
        index_generation=hit.get("index_generation"),
        language=hit.get("language"),
        symbol_id=str(hit.get("symbol_id") or "") or None,
        qualified_name=hit.get("qualified_name"),
        start_byte=hit.get("start_byte"),
        end_byte=hit.get("end_byte"),
        authorized=bool(hit.get("authorized", True)),
        capability_tier=hit.get("capability_tier"),
        match_channels=list(hit.get("match_channels") or []),
        channel_scores=dict(hit.get("channel_scores") or {}),
        score=float(hit["score"]) if hit.get("score") is not None else None,
        rerank_score=float(hit["rerank_score"]) if hit.get("rerank_score") is not None else None,
        summary=hit.get("summary"),
    )


def build_evidence_pack(rows: list[dict[str, Any]]) -> list[EvidenceSpan]:
    return [evidence_from_hit(row) for row in rows if (row.get("file_path") or row.get("path"))]


def normalize_hits(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [normalize_hit(row) for row in rows]
