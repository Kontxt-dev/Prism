"""Build AST-aware code chunks for embedding and retrieval."""

from __future__ import annotations

from typing import Any

from app.intelligence.hashing import chunk_id, sha256_text

MAX_CHUNK_CHARS = 1800
OVERLAP_CHARS = 200

# Reserved chunk_index bands:
# 0..9999     — symbol body parts
# 10000       — file overview
# 20000+      — source residuals (unclaimed spans)
FILE_OVERVIEW_CHUNK_INDEX = 10_000
RESIDUAL_CHUNK_INDEX_BASE = 20_000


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
            window = body[start:end]
            # Prefer AST-ish boundaries (closing braces, blank lines) then whitespace.
            split_at = -1
            for token in ("\n}\n", "\n}\r\n", "\n\n", "};\n"):
                idx = window.rfind(token)
                if idx > max_chars // 4:
                    split_at = start + idx + len(token)
                    break
            if split_at <= start:
                split_at = body.rfind("\n", start + max_chars // 2, end)
            if split_at <= start:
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
        # Advance past the non-overlapping prefix so the next find() starts in the
        # overlap region of the body (matches _split_body's start = end - OVERLAP).
        non_overlap = max(len(part) - OVERLAP_CHARS, 1)
        cursor = part_start_offset + non_overlap
    return spans


def _non_module_spans(symbols: list[dict[str, Any]]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for sym in symbols:
        if (sym.get("kind") or "").lower() == "module":
            continue
        start = max(1, int(sym.get("start_line") or 1))
        end = max(start, int(sym.get("end_line") or start))
        spans.append((start, end))
    spans.sort()
    return spans


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    merged: list[tuple[int, int]] = [spans[0]]
    for start, end in spans[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + 1:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _unclaimed_ranges(total_lines: int, claimed: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if total_lines <= 0:
        return []
    merged = _merge_spans(claimed)
    gaps: list[tuple[int, int]] = []
    cursor = 1
    for start, end in merged:
        if cursor < start:
            gaps.append((cursor, start - 1))
        cursor = max(cursor, end + 1)
    if cursor <= total_lines:
        gaps.append((cursor, total_lines))
    return gaps


def compute_line_coverage(
    *,
    source: str,
    symbols: list[dict[str, Any]],
    chunks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return real line-coverage stats for a source file."""
    lines = source.splitlines()
    total = len(lines)
    non_empty = {i + 1 for i, line in enumerate(lines) if line.strip()}
    covered: set[int] = set()
    for start, end in _non_module_spans(symbols):
        covered.update(range(start, end + 1))
    if chunks:
        for chunk in chunks:
            kind = (chunk.get("kind") or "").lower()
            if kind in {"file_overview"}:
                continue
            start = int(chunk.get("start_line") or 0)
            end = int(chunk.get("end_line") or start)
            if start > 0:
                covered.update(range(start, max(start, end) + 1))
    covered_non_empty = non_empty & covered
    uncovered = sorted(non_empty - covered)
    ratio = (len(covered_non_empty) / len(non_empty)) if non_empty else 1.0
    return {
        "total_lines": total,
        "non_empty_lines": len(non_empty),
        "covered_non_empty_lines": len(covered_non_empty),
        "uncovered_non_empty_lines": len(uncovered),
        "line_coverage": round(ratio, 4),
        "uncovered_line_numbers": uncovered[:50],
    }


def _build_residual_chunks(
    *,
    project_id: str,
    path: str,
    source: str,
    symbols: list[dict[str, Any]],
    language: str | None,
    source_stream: str | None,
) -> list[dict[str, Any]]:
    lines = source.splitlines()
    if not lines:
        return []
    claimed = _non_module_spans(symbols)
    gaps = _unclaimed_ranges(len(lines), claimed)
    chunks: list[dict[str, Any]] = []
    residual_index = 0
    for gap_start, gap_end in gaps:
        # Skip pure-whitespace gaps.
        body_lines = lines[gap_start - 1 : gap_end]
        if not any(line.strip() for line in body_lines):
            continue
        body = "\n".join(body_lines)
        header = "\n".join(
            [
                f"File: {path}",
                "Kind: source_residual",
                f"Lines: {gap_start}-{gap_end}",
                "Note: Unclaimed source span (imports, constants, or module-level code)",
            ]
        )
        body_parts = _split_body(body) if body else [""]
        part_spans = (
            _line_spans_for_parts(body, [p for p in body_parts if p], start_line=gap_start)
            if body
            else [(gap_start, gap_end)]
        )
        for part_i, part in enumerate(body_parts):
            text = "\n".join([header, part] if part else [header])
            content_hash = sha256_text(text)
            if part_i < len(part_spans):
                part_start, part_end = part_spans[part_i]
            else:
                part_start, part_end = gap_start, gap_end
            chunks.append(
                {
                    "chunk_id": chunk_id(
                        project_id,
                        path,
                        symbol_id_value=None,
                        chunk_index=RESIDUAL_CHUNK_INDEX_BASE + residual_index,
                        content_hash=content_hash,
                    ),
                    "file_path": path,
                    "symbol_id": None,
                    "chunk_index": RESIDUAL_CHUNK_INDEX_BASE + residual_index,
                    "kind": "source_residual",
                    "language": language,
                    "source_stream": source_stream,
                    "start_line": part_start,
                    "end_line": max(part_start, part_end),
                    "content_hash": content_hash,
                    "text": text,
                }
            )
            residual_index += 1
    return chunks


def build_chunks_for_symbols(
    *,
    project_id: str,
    symbols: list[dict[str, Any]],
    language_by_path: dict[str, str | None] | None = None,
    file_sources: dict[str, str] | None = None,
    source_stream_by_path: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Create contextualized symbol-body chunks, residuals, and file overviews."""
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

    # Residual chunks for unclaimed source spans (module-level constants, imports, etc.).
    all_paths = set(by_path.keys()) | set(file_sources.keys())
    for path in sorted(all_paths):
        source_text = file_sources.get(path)
        if not source_text:
            continue
        path_syms = by_path.get(path, [])
        # Also include symbols that had empty body but still claim spans.
        if not path_syms:
            path_syms = [s for s in symbols if s.get("file_path") == path]
        residuals = _build_residual_chunks(
            project_id=project_id,
            path=path,
            source=source_text,
            symbols=path_syms,
            language=language_by_path.get(path),
            source_stream=source_stream_by_path.get(path),
        )
        chunks.extend(residuals)
        if path not in by_path and (path_syms or residuals):
            by_path[path] = path_syms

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
                    chunk_index=FILE_OVERVIEW_CHUNK_INDEX,
                    content_hash=content_hash,
                ),
                "file_path": path,
                "symbol_id": None,
                "chunk_index": FILE_OVERVIEW_CHUNK_INDEX,
                "kind": "file_overview",
                "language": language_by_path.get(path),
                "source_stream": source_stream_by_path.get(path),
                "start_line": 1,
                "end_line": max(int(s.get("end_line") or 1) for s in syms) if syms else 1,
                "content_hash": content_hash,
                "text": text,
            }
        )

    return chunks
