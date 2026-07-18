"""Typed evidence envelopes for symbols, passages, edges, and documents."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.intelligence.hashing import sha256_text

EXTRACTOR_TREE_SITTER = "tree_sitter"
EXTRACTOR_DOCUMENT = "document_chunker"
EXTRACTOR_SCIP = "scip"
EXTRACTOR_ZOEKT = "zoekt"
EXTRACTOR_VERSION = "1.0.0"


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(slots=True)
class EvidenceEnvelope:
    evidence_id: str
    evidence_type: str
    project_id: str
    source_stream: str
    path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    blob_hash: str | None = None
    revision_id: str | None = None
    extractor: str = EXTRACTOR_TREE_SITTER
    extractor_version: str = EXTRACTOR_VERSION
    confidence: float = 1.0
    confidence_components: dict[str, float] = field(default_factory=dict)
    observed_at: str = field(default_factory=_now_iso)
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        extras = payload.pop("extras", {}) or {}
        payload.update(extras)
        return {k: v for k, v in payload.items() if v is not None}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


def make_symbol_evidence(
    *,
    project_id: str,
    source_stream: str,
    file_path: str,
    qualified_name: str,
    signature_hash: str,
    kind: str,
    start_line: int,
    end_line: int,
    symbol_id_value: str,
    blob_hash: str | None = None,
    revision_id: str | None = None,
    extractor: str = EXTRACTOR_TREE_SITTER,
) -> EvidenceEnvelope:
    evidence_id = sha256_text(
        "|".join(
            [
                "symbol",
                project_id,
                file_path,
                qualified_name,
                signature_hash,
                str(start_line),
                str(end_line),
                source_stream,
            ]
        )
    )
    return EvidenceEnvelope(
        evidence_id=evidence_id,
        evidence_type="symbol",
        project_id=project_id,
        source_stream=source_stream,
        path=file_path,
        start_line=start_line,
        end_line=end_line,
        blob_hash=blob_hash,
        revision_id=revision_id,
        extractor=extractor,
        confidence=1.0,
        confidence_components={"span": 1.0, "parser": 0.95},
        extras={
            "symbol_id": symbol_id_value,
            "qualified_name": qualified_name,
            "kind": kind,
            "signature_hash": signature_hash,
        },
    )


def make_chunk_evidence(
    *,
    project_id: str,
    source_stream: str | None,
    file_path: str,
    chunk_id_value: str,
    kind: str,
    start_line: int,
    end_line: int,
    content_hash: str,
    symbol_id_value: str | None = None,
    blob_hash: str | None = None,
    revision_id: str | None = None,
    extractor: str | None = None,
) -> EvidenceEnvelope:
    stream = source_stream or "default"
    extractor_name = extractor or (
        EXTRACTOR_DOCUMENT if kind.startswith(("markdown", "config", "document", "sql")) else EXTRACTOR_TREE_SITTER
    )
    evidence_id = sha256_text(
        "|".join(
            [
                "chunk",
                project_id,
                file_path,
                chunk_id_value,
                content_hash,
                str(start_line),
                str(end_line),
                stream,
            ]
        )
    )
    return EvidenceEnvelope(
        evidence_id=evidence_id,
        evidence_type="passage",
        project_id=project_id,
        source_stream=stream,
        path=file_path,
        start_line=start_line,
        end_line=end_line,
        blob_hash=blob_hash or content_hash,
        revision_id=revision_id,
        extractor=extractor_name,
        confidence=0.95,
        confidence_components={"span": 0.95, "content_hash": 1.0},
        extras={
            "chunk_id": chunk_id_value,
            "chunk_kind": kind,
            "symbol_id": symbol_id_value,
            "content_hash": content_hash,
        },
    )
