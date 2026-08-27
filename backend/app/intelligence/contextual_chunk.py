"""Index-time LLM chunk context generation with file-level batching."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class FileContentCache:
    """In-process cache: read each source file once per enrichment worker run."""

    _entries: dict[tuple[str, str, str], str] = field(default_factory=dict)

    def get(
        self,
        *,
        project_id: str,
        file_path: str,
        content_hash: str,
        root_path: str | None,
        chunks: list[dict[str, Any]],
        max_chars: int,
    ) -> str:
        key = (project_id, file_path.replace("\\", "/"), content_hash)
        if key in self._entries:
            return self._entries[key]
        text = _load_file_text(
            file_path=file_path,
            root_path=root_path,
            chunks=chunks,
            max_chars=max_chars,
        )
        self._entries[key] = text
        return text


def _load_file_text(
    *,
    file_path: str,
    root_path: str | None,
    chunks: list[dict[str, Any]],
    max_chars: int,
) -> str:
    normalized = file_path.replace("\\", "/")
    if root_path:
        candidate = Path(root_path) / normalized
        if candidate.is_file():
            try:
                return candidate.read_text(encoding="utf-8", errors="replace")[:max_chars]
            except OSError:
                pass
    stitched = "\n".join(
        str(c.get("text") or "")
        for c in sorted(chunks, key=lambda row: int(row.get("start_line") or 0))
    )
    return stitched[:max_chars]


def chunk_embed_document(chunk: dict[str, Any]) -> str:
    """Build dense/BM25 document text for a code chunk."""
    from app.intelligence.contextual_index import bm25_document_from_evidence

    return bm25_document_from_evidence(
        {
            "file_path": chunk.get("file_path"),
            "language": chunk.get("language"),
            "start_line": chunk.get("start_line"),
            "end_line": chunk.get("end_line"),
            "text": chunk.get("text"),
            "model_context": chunk.get("model_context"),
        }
    )
