from __future__ import annotations

from typing import Any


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
