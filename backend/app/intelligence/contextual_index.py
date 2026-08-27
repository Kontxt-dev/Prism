"""Contextual BM25/FTS text + Voyage code-4 embedding policy helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


VOYAGE_CODE_MODEL = "voyage-code-4"
VOYAGE_RERANK_MODEL = "rerank-2.5"
DEFAULT_OUTPUT_DIMENSION = 1024


@dataclass(frozen=True)
class EmbeddingPolicy:
    model: str = VOYAGE_CODE_MODEL
    dimensions: int = DEFAULT_OUTPUT_DIMENSION
    document_input_type: str = "document"
    query_input_type: str = "query"
    normalize: bool = True


def build_contextual_embed_text(
    *,
    repository: str | None,
    path: str,
    language: str | None,
    file_role: str | None,
    qualified_symbol: str | None,
    signature: str | None,
    enclosing_symbols: list[str] | None,
    imports: list[str] | None,
    revision: str | None,
    start_line: int | None,
    end_line: int | None,
    body: str,
    optional_model_context: str | None = None,
) -> str:
    """Deterministic contextual header + body for dense and BM25 indexes."""
    parts = [
        f"Repository: {repository}" if repository else None,
        f"File: {path}",
        f"Language: {language}" if language else None,
        f"Role: {file_role}" if file_role else None,
        f"Symbol: {qualified_symbol}" if qualified_symbol else None,
        f"Signature: {signature}" if signature else None,
        f"Enclosing: {', '.join(enclosing_symbols)}" if enclosing_symbols else None,
        f"Imports: {', '.join(imports[:12])}" if imports else None,
        f"Revision: {revision}" if revision else None,
        f"Lines: {start_line}-{end_line}" if start_line is not None else None,
    ]
    header = "\n".join(p for p in parts if p)
    chunks = [header]
    if optional_model_context:
        chunks.append(f"Context: {optional_model_context.strip()[:400]}")
    if body:
        chunks.append(body)
    return "\n".join(chunks)


def bm25_document_from_evidence(row: dict[str, Any]) -> str:
    return build_contextual_embed_text(
        repository=row.get("repository") or row.get("project_name"),
        path=str(row.get("file_path") or row.get("path") or ""),
        language=row.get("language"),
        file_role=row.get("file_role") or row.get("file_class"),
        qualified_symbol=row.get("qualified_name"),
        signature=row.get("signature"),
        enclosing_symbols=row.get("enclosing_symbols"),
        imports=row.get("imports"),
        revision=row.get("revision") or row.get("commit_sha"),
        start_line=row.get("start_line"),
        end_line=row.get("end_line"),
        body=str(row.get("text") or row.get("body") or ""),
        optional_model_context=row.get("model_context"),
    )


DEFAULT_EMBEDDING_POLICY = EmbeddingPolicy()
