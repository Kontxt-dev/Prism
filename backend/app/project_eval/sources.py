"""Reconstruct indexed source windows without executing user code."""

from __future__ import annotations

from typing import Any


def reconstruct_file_text(chunks: list[dict[str, Any]]) -> str:
    if not chunks:
        return ""
    ordered = sorted(
        chunks,
        key=lambda row: (int(row.get("start_line") or 0), int(row.get("chunk_index") or 0)),
    )
    if len(ordered) == 1:
        return str(ordered[0].get("text") or "")
    lines: dict[int, str] = {}
    for row in ordered:
        text = str(row.get("text") or "")
        start = int(row.get("start_line") or 1)
        parts = text.split("\n")
        for offset, line in enumerate(parts):
            lines.setdefault(start + offset, line)
    if not lines:
        return ""
    max_line = max(lines)
    return "\n".join(lines.get(i, "") for i in range(1, max_line + 1))


def window_lines(source: str, start_line: int, end_line: int) -> str:
    if not source:
        return ""
    rows = source.split("\n")
    start = max(1, int(start_line or 1))
    end = max(start, int(end_line or start))
    return "\n".join(rows[start - 1 : end])


def line_at(source: str, line: int) -> str:
    rows = source.split("\n")
    idx = int(line) - 1
    if idx < 0 or idx >= len(rows):
        return ""
    return rows[idx]


def splice_read_window(existing: str, numbered: list[tuple[int, str]]) -> str:
    """Merge a read_file window into reconstructed source (one extra read)."""
    if not numbered:
        return existing
    rows = existing.split("\n") if existing else []
    max_n = max(n for n, _ in numbered)
    if max_n > len(rows):
        rows.extend([""] * (max_n - len(rows)))
    for n, text in numbered:
        if n < 1:
            continue
        if n > len(rows):
            rows.extend([""] * (n - len(rows)))
        rows[n - 1] = text
    return "\n".join(rows)


def line_ranges_to_bytes(source: str, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Map 1-based line hunks to UTF-8 byte spans for AST mutation (diff-only)."""
    if not source or not ranges:
        return []
    raw = source.encode("utf-8")
    starts = [0]
    for i, byte in enumerate(raw):
        if byte == 0x0A:
            starts.append(i + 1)
    out: list[tuple[int, int]] = []
    n_lines = len(starts)
    for start_line, end_line in ranges:
        a = max(1, int(start_line))
        b = max(a, int(end_line))
        i0 = starts[a - 1] if a - 1 < n_lines else len(raw)
        i1 = starts[b] if b < n_lines else len(raw)
        if i1 > i0:
            out.append((i0, i1))
    return out
