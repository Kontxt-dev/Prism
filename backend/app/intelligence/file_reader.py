from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_READ_LINES = 400
MAX_READ_CHARS = 24000
OUTLINE_SYMBOL_LIMIT = 80
_CONTEXT_PAD = 3


@dataclass
class SymbolEntry:
    name: str
    kind: str
    start_line: int
    end_line: int
    signature: str = ""

    @property
    def line_count(self) -> int:
        return max(1, self.end_line - self.start_line + 1)


@dataclass
class FileReadResult:
    kind: str
    path: str = ""
    resolved_from: str = ""
    language: str = ""
    candidates: list[str] = field(default_factory=list)
    total_lines: int = 0
    start_line: int = 0
    end_line: int = 0
    lines: list[tuple[int, str]] = field(default_factory=list)
    symbols: list[SymbolEntry] = field(default_factory=list)
    matched_symbol: str = ""
    truncated: bool = False
    gaps: list[tuple[int, int]] = field(default_factory=list)
    note: str = ""

    def render(self) -> str:
        if self.kind == "not_found":
            head = f"No indexed file matches '{self.path}'."
            if self.candidates:
                return (
                    head
                    + "\n\nIndexed files that look close:\n"
                    + "\n".join(f"  {c}" for c in self.candidates)
                    + "\n\nRe-call read_file with one of these paths, "
                    "or use list_files to browse."
                )
            return head + " Use list_files to see what is indexed."

        if self.kind == "no_content":
            return (
                f"{self.path} is indexed but no readable content is stored for it "
                "(it may be binary, empty, or excluded from chunking)."
            )

        header = f"{self.path}"
        if self.resolved_from:
            header += f"  (resolved from '{self.resolved_from}')"
        if self.language:
            header += f"  [{self.language}]"
        header += f"  {self.total_lines} lines total"

        if self.kind == "outline":
            out = [header, ""]
            out.append(
                f"Too large to return whole ({self.total_lines} lines). "
                f"Structure only — {len(self.symbols)} symbol(s):"
            )
            out.append("")
            for sym in self.symbols:
                label = f"  {sym.start_line:>5}-{sym.end_line:<5} {sym.kind:<10} {sym.name}"
                if sym.signature:
                    label += f"  {_clip(sym.signature, 110)}"
                out.append(label)
            if self.truncated:
                out.append("  ... more symbols not shown")
            out.append("")
            out.append(
                "No code is shown above. Call read_file again with `symbol` set to one of "
                "these names, or with `start_line`/`end_line`, to see the actual code."
            )
            return "\n".join(out)

        out = [header]
        if self.matched_symbol:
            out[0] += f"  — symbol '{self.matched_symbol}'"
        out.append(f"Showing lines {self.start_line}-{self.end_line}.")
        if self.note:
            out.append(self.note)
        out.append("")
        prev = None
        for number, text in self.lines:
            if prev is not None and number != prev + 1:
                out.append(f"  ... lines {prev + 1}-{number - 1} not stored in the index ...")
            out.append(f"{number:>6}| {text}")
            prev = number
        out.append("")
        if self.truncated:
            out.append(
                "Output was capped. Call read_file again with a narrower "
                "`start_line`/`end_line` window for the rest."
            )
        out.append(
            f"Exact file content with real line numbers. Cite it as `{self.path}:"
            f"{self.start_line}-{self.end_line}` (or any narrower range shown above) and "
            "quote the lines verbatim."
        )
        return "\n".join(out)


def _clip(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _normalize(path: str) -> str:
    return (path or "").replace("\\", "/").strip().strip("/")


def resolve_file(paths: list[str], wanted: str) -> tuple[str, str] | None:
    target = _normalize(wanted)
    if not target:
        return None
    by_norm: dict[str, str] = {}
    for original in paths:
        norm = _normalize(original)
        if norm:
            by_norm.setdefault(norm, original)

    if target in by_norm:
        return by_norm[target], ""

    suffix_hits = sorted(n for n in by_norm if n.endswith("/" + target))
    if len(suffix_hits) == 1:
        return by_norm[suffix_hits[0]], target

    base = target.rsplit("/", 1)[-1].lower()
    base_hits = sorted(n for n in by_norm if n.rsplit("/", 1)[-1].lower() == base)
    if len(base_hits) == 1:
        return by_norm[base_hits[0]], target
    return None


def file_candidates(paths: list[str], wanted: str, *, limit: int = 10) -> list[str]:
    target = _normalize(wanted).lower()
    if not target:
        return []
    base = target.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0]
    scored: list[tuple[int, int, str]] = []
    for original in paths:
        norm = _normalize(original)
        if not norm:
            continue
        leaf = norm.rsplit("/", 1)[-1].lower()
        if leaf == base:
            rank = 0
        elif leaf.rsplit(".", 1)[0] == stem:
            rank = 1
        elif stem and stem in leaf:
            rank = 2
        elif target in norm.lower():
            rank = 3
        else:
            continue
        scored.append((rank, len(norm), norm))
    scored.sort()
    return [path for _, _, path in scored[:limit]]


_CHUNK_HEADER_KEYS = (
    "File:",
    "Symbol:",
    "Kind:",
    "Receiver:",
    "Scope:",
    "Signature:",
    "Docstring:",
    "Lines:",
    "Note:",
)
_SKIP_CHUNK_KINDS = {"file_overview"}


def strip_chunk_header(text: str) -> str:
    """Drop the ``Key: value`` preamble, including multi-line field values.

    ``Docstring:`` and ``Signature:`` values wrap onto indented continuation
    lines. Stopping at the first line that is not itself a ``Key:`` line left
    those continuations in the body, and because :func:`_lines_from_chunks`
    maps the first body line onto ``start_line``, every line number in that
    chunk shifted by the number of leftover lines.
    """
    lines = text.split("\n")
    cut = 0
    in_field = False
    for line in lines:
        if line.startswith(_CHUNK_HEADER_KEYS):
            cut += 1
            in_field = True
            continue
        # A wrapped field value: indented, or blank between header lines.
        if in_field and (line.startswith((" ", "\t")) or not line.strip()):
            cut += 1
            continue
        break
    # A blank separator line between header and body belongs to the header.
    while cut < len(lines) and cut and not lines[cut - 1].strip() and not lines[cut].strip():
        cut += 1
    return "\n".join(lines[cut:])


def _chunk_span(chunk: dict[str, Any]) -> tuple[int, int]:
    start = int(chunk.get("start_line") or 1) or 1
    end = int(chunk.get("end_line") or start) or start
    if end < start:
        start, end = end, start
    return start, end


def _lines_from_chunks(chunks: list[dict[str, Any]]) -> dict[int, str]:
    numbered: dict[int, str] = {}
    # Narrowest chunk first. Chunks overlap — a precise symbol body and a wide
    # ``symbol_body_part`` slice can both cover a line — and the first writer
    # wins below. The tighter span is the more trustworthy line mapping.
    ordered = sorted(
        chunks,
        key=lambda c: (
            _chunk_span(c)[1] - _chunk_span(c)[0],
            _chunk_span(c)[0],
            int(c.get("chunk_index") or 0),
        ),
    )
    for chunk in ordered:
        if str(chunk.get("kind") or "").lower() in _SKIP_CHUNK_KINDS:
            continue
        body = strip_chunk_header(str(chunk.get("text") or ""))
        if not body.strip():
            continue
        start, end = _chunk_span(chunk)
        body_lines = body.split("\n")
        span = end - start + 1
        if len(body_lines) > span:
            # Anything the header stripper missed sits in front of the code, so
            # the code is the tail. Trimming the head kept the leftovers and
            # pushed every real line forward.
            body_lines = body_lines[-span:]
        for offset, line in enumerate(body_lines):
            numbered.setdefault(start + offset, line)
    return numbered


def _symbol_entries(rows: list[dict[str, Any]]) -> list[SymbolEntry]:
    entries: list[SymbolEntry] = []
    for row in rows:
        name = str(row.get("qualified_name") or row.get("name") or "").strip()
        if not name:
            continue
        entries.append(
            SymbolEntry(
                name=name,
                kind=str(row.get("kind") or "symbol"),
                start_line=int(row.get("start_line") or 1),
                end_line=int(row.get("end_line") or row.get("start_line") or 1),
                signature=str(row.get("signature") or ""),
            )
        )
    entries.sort(key=lambda s: s.start_line)
    return entries


def _match_symbol(entries: list[SymbolEntry], wanted: str) -> SymbolEntry | None:
    target = (wanted or "").strip()
    if not target:
        return None
    lowered = target.lower()
    for entry in entries:
        if entry.name.lower() == lowered:
            return entry
    tail_hits = [
        e for e in entries if e.name.lower().rsplit(".", 1)[-1] == lowered.rsplit(".", 1)[-1]
    ]
    if len(tail_hits) == 1:
        return tail_hits[0]
    partial = [e for e in entries if lowered in e.name.lower()]
    if len(partial) == 1:
        return partial[0]
    if tail_hits:
        return tail_hits[0]
    return None


def build_file_read(
    *,
    path: str,
    resolved_from: str = "",
    language: str = "",
    chunks: list[dict[str, Any]],
    symbol_rows: list[dict[str, Any]],
    symbol: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
    max_lines: int = MAX_READ_LINES,
    max_chars: int = MAX_READ_CHARS,
) -> FileReadResult:
    numbered = _lines_from_chunks(chunks)
    entries = _symbol_entries(symbol_rows)
    if not numbered:
        return FileReadResult(
            kind="no_content", path=path, resolved_from=resolved_from, language=language
        )

    total_lines = max(numbered)
    base = FileReadResult(
        kind="content",
        path=path,
        resolved_from=resolved_from,
        language=language,
        total_lines=total_lines,
    )

    matched: SymbolEntry | None = None
    note = ""
    if symbol:
        matched = _match_symbol(entries, symbol)
        if matched is None:
            if entries:
                base.kind = "outline"
                base.symbols = entries[:OUTLINE_SYMBOL_LIMIT]
                base.truncated = len(entries) > OUTLINE_SYMBOL_LIMIT
                return base
            note = f"No symbol named '{symbol}' is indexed in this file; showing the file instead."
        else:
            start_line = max(1, matched.start_line - _CONTEXT_PAD)
            end_line = matched.end_line + _CONTEXT_PAD

    explicit_window = start_line is not None or end_line is not None
    if not explicit_window and total_lines > max_lines:
        if entries:
            base.kind = "outline"
            base.symbols = entries[:OUTLINE_SYMBOL_LIMIT]
            base.truncated = len(entries) > OUTLINE_SYMBOL_LIMIT
            return base
        start_line, end_line = 1, max_lines
        note = (
            f"File has no indexed symbols to outline; showing the first {max_lines} lines."
        )

    lo = max(1, int(start_line or 1))
    hi = int(end_line or total_lines)
    if hi < lo:
        lo, hi = hi, lo
    hi = min(hi, total_lines)

    truncated = False
    if hi - lo + 1 > max_lines:
        hi = lo + max_lines - 1
        truncated = True

    selected: list[tuple[int, str]] = []
    used = 0
    for number in range(lo, hi + 1):
        text = numbered.get(number)
        if text is None:
            continue
        if used + len(text) + 1 > max_chars:
            truncated = True
            break
        selected.append((number, text))
        used += len(text) + 1

    if not selected:
        base.kind = "no_content"
        return base

    base.lines = selected
    base.start_line = selected[0][0]
    base.end_line = selected[-1][0]
    base.truncated = truncated
    base.matched_symbol = matched.name if matched else ""
    base.note = note
    base.symbols = entries[:OUTLINE_SYMBOL_LIMIT]
    return base


def _enclosing_symbol(entries: list[SymbolEntry], start: int, end: int) -> str:
    best: SymbolEntry | None = None
    for entry in entries:
        if (
            entry.start_line <= start
            and entry.end_line >= end
            and (best is None or entry.line_count < best.line_count)
        ):
            best = entry
    if best is not None:
        return best.name
    overlapping = [e for e in entries if e.start_line <= end and e.end_line >= start]
    if len(overlapping) == 1:
        return overlapping[0].name
    return ""


def read_evidence_symbols(result: FileReadResult) -> list[dict[str, Any]]:
    if result.kind != "content" or not result.lines:
        return []
    runs: list[list[tuple[int, str]]] = []
    for number, text in result.lines:
        if runs and number == runs[-1][-1][0] + 1:
            runs[-1].append((number, text))
        else:
            runs.append([(number, text)])

    rows: list[dict[str, Any]] = []
    for run in runs:
        start = run[0][0]
        end = run[-1][0]
        code = "\n".join(text for _, text in run)
        if not code.strip():
            continue
        name = result.matched_symbol or _enclosing_symbol(result.symbols, start, end)
        rows.append(
            {
                "qualified_name": name or f"{result.path}:{start}-{end}",
                "file_path": result.path,
                "lines": f"{start}-{end}",
                "signature": None,
                "summary": None,
                "code": code,
                "chunk_text": code,
                "start_line": start,
                "end_line": end,
                "score": None,
                "rerank_score": None,
                "match_channels": ["read_file"],
                "channel_scores": {},
                "kind": "file_read",
                "language": result.language or None,
            }
        )
    return rows


def read_summary(result: FileReadResult) -> dict[str, Any]:
    return {
        "kind": result.kind,
        "path": result.path,
        "language": result.language,
        "total_lines": result.total_lines,
        "start_line": result.start_line,
        "end_line": result.end_line,
        "lines_returned": len(result.lines),
        "symbol": result.matched_symbol,
        "symbol_count": len(result.symbols),
        "truncated": result.truncated,
    }
