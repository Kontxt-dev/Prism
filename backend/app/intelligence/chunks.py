"""Build AST-aware code chunks for embedding and retrieval."""

from __future__ import annotations

from typing import Any

from app.intelligence.hashing import chunk_id, sha256_text

MAX_CHUNK_CHARS = 1800
OVERLAP_CHARS = 200


def _header_parts(sym: dict[str, Any], path: str) -> list[str]:
    parts = [
        f"File: {path}",
        f"Symbol: {sym['qualified_name']}",
        f"Kind: {sym.get('kind') or 'unknown'}",
    ]
    if sym.get("receiver"):
        parts.append(f"Receiver: {sym['receiver']}")
    if sym.get("scope"):
        parts.append(f"Scope: {sym['scope']}")
    if sym.get("signature"):
        parts.append(f"Signature: {sym['signature']}")
    if sym.get("docstring"):
        parts.append(f"Docstring: {sym['docstring']}")
    return parts


def _split_body(body: str, *, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    body = body.strip()
    if not body:
        return []
    if len(body) <= max_chars:
        return [body]
    parts: list[str] = []
    start = 0
    while start < len(body):
        end = min(len(body), start + max_chars)
        if end < len(body):
            # Prefer split on whitespace near the window edge
            split_at = body.rfind(" ", start + max_chars // 2, end)
            if split_at > start:
                end = split_at
        parts.append(body[start:end].strip())
        if end >= len(body):
            break
        start = max(end - OVERLAP_CHARS, start + 1)
    return [p for p in parts if p]


def _line_spans_for_parts(
    body: str,
    parts: list[str],
    *,
    start_line: int,
) -> list[tuple[int, int]]:
    """Map each body part back to exact line numbers within the original span."""
    if not parts:
        return []
    if len(parts) == 1:
        end = start_line + max(0, body.count("\n"))
        return [(start_line, max(start_line, end))]

    spans: list[tuple[int, int]] = []
    cursor = 0
    for part in parts:
        idx = body.find(part, cursor)
        if idx < 0:
            idx = cursor
        part_start_offset = idx
        part_end_offset = idx + len(part)
        part_start_line = start_line + body.count("\n", 0, part_start_offset)
        part_end_line = start_line + body.count("\n", 0, part_end_offset)
        spans.append((part_start_line, max(part_start_line, part_end_line)))
        cursor = max(part_end_offset - OVERLAP_CHARS, part_end_offset)
    return spans


def build_chunks_for_symbols(
    *,
    project_id: str,
    symbols: list[dict[str, Any]],
    language_by_path: dict[str, str | None] | None = None,
    file_sources: dict[str, str] | None = None,
    source_stream_by_path: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Create contextualized symbol-body chunks (split large bodies) + file overviews."""
    language_by_path = language_by_path or {}
    file_sources = file_sources or {}
    source_stream_by_path = source_stream_by_path or {}
    chunks: list[dict[str, Any]] = []
    by_path: dict[str, list[dict[str, Any]]] = {}

    for sym in symbols:
        path = sym["file_path"]
        body = (sym.get("body_snippet") or "").strip()
        signature = (sym.get("signature") or "").strip()
        source_text = file_sources.get(path)
        if source_text:
            lines = source_text.splitlines()
            start_line = max(1, int(sym.get("start_line") or 1))
            end_line = max(start_line, int(sym.get("end_line") or start_line))
            if start_line <= len(lines):
                end_line = min(len(lines), end_line)
                body = "\n".join(lines[start_line - 1 : end_line]).strip()
        if not body and not signature:
            continue
        by_path.setdefault(path, []).append(sym)
        header = "\n".join(_header_parts(sym, path))
        body_parts = _split_body(body) if body else [""]
        sid = sym.get("symbol_id")
        start_line = int(sym.get("start_line") or 1)
        end_line = int(sym.get("end_line") or start_line)
        part_spans = (
            _line_spans_for_parts(body, [p for p in body_parts if p], start_line=start_line)
            if body
            else [(start_line, end_line)]
        )
        for chunk_index, part in enumerate(body_parts):
            text_parts = [header]
            if part:
                text_parts.append(part)
            elif signature and chunk_index == 0:
                pass  # signature already in header
            text = "\n".join(text_parts)
            content_hash = sha256_text(text)
            kind = "symbol_body" if chunk_index == 0 else "symbol_body_part"
            if chunk_index < len(part_spans):
                part_start, part_end = part_spans[chunk_index]
            else:
                part_start, part_end = start_line, end_line
            chunks.append(
                {
                    "chunk_id": chunk_id(
                        project_id,
                        path,
                        symbol_id_value=sid,
                        chunk_index=chunk_index,
                        content_hash=content_hash,
                    ),
                    "file_path": path,
                    "symbol_id": sid,
                    "chunk_index": chunk_index,
                    "kind": kind,
                    "language": language_by_path.get(path) or sym.get("language"),
                    "source_stream": source_stream_by_path.get(path),
                    "start_line": part_start,
                    "end_line": max(part_start, part_end),
                    "content_hash": content_hash,
                    "text": text,
                }
            )

    # File overview chunks for hierarchical localization
    for path, syms in by_path.items():
        declarations = [
            f"- {s.get('kind')}: {s['qualified_name']} L{s.get('start_line')}-{s.get('end_line')}"
            for s in syms
            if s.get("kind") != "module"
        ][:80]
        if not declarations:
            continue
        text = "\n".join([f"File overview: {path}", "Symbols:", *declarations])
        content_hash = sha256_text(text)
        chunks.append(
            {
                "chunk_id": chunk_id(
                    project_id,
                    path,
                    symbol_id_value=None,
                    chunk_index=10_000,
                    content_hash=content_hash,
                ),
                "file_path": path,
                "symbol_id": None,
                "chunk_index": 10_000,
                "kind": "file_overview",
                "language": language_by_path.get(path),
                "source_stream": source_stream_by_path.get(path),
                "start_line": 1,
                "end_line": max(int(s.get("end_line") or 1) for s in syms),
                "content_hash": content_hash,
                "text": text,
            }
        )

    return chunks
