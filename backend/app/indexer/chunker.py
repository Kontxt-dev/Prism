"""Code chunker — splits source files into fixed-size character chunks for embedding.

Each file is split into overlapping chunks (~2000 chars by default).
Large files produce many chunks; each chunk gets its own embedding in Qdrant.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.config import settings


@dataclass
class Chunk:
    path: str
    text: str
    start_line: int = 0
    end_line: int = 0
    language: str | None = None
    symbol_name: str | None = None
    chunk_index: int = 0
    total_chunks: int = 1

    @property
    def char_count(self) -> int:
        return len(self.text)


def _split_by_chars(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    """Split text into overlapping chunks of max_chars, breaking at newlines."""
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            nl = text.rfind("\n", start, end)
            if nl > start + max_chars // 4:
                end = nl + 1
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = end - overlap_chars
    return chunks


def chunk_file(
    path: str,
    language: str | None,
    content: bytes,
    symbols: list[str] | None = None,
    max_chars: int | None = None,
    overlap_chars: int | None = None,
) -> list[Chunk]:
    """Split a file into character-based chunks suitable for embedding."""
    max_c = max_chars or settings.indexer_chunk_size_chars
    overlap_c = overlap_chars or settings.indexer_chunk_overlap_chars

    text = content.decode("utf-8", errors="ignore")
    if not text.strip():
        return []

    raw_chunks = _split_by_chars(text, max_c, overlap_c)
    result: list[Chunk] = []
    cumulative_lines = 0

    for i, chunk_text in enumerate(raw_chunks):
        lines_in_chunk = chunk_text.count("\n")
        result.append(Chunk(
            path=path,
            text=chunk_text,
            start_line=cumulative_lines,
            end_line=cumulative_lines + lines_in_chunk,
            language=language,
            chunk_index=i,
            total_chunks=len(raw_chunks),
        ))
        cumulative_lines += lines_in_chunk

    return result
