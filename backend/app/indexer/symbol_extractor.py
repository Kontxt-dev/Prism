"""Lightweight symbol extractor — regex-based (no tree-sitter dependency).

For a deep scan, this reads each file and extracts top-level definitions
(functions, classes, interfaces, etc.) to build summaries.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_PATTERNS: dict[str, list[re.Pattern]] = {
    "python": [
        re.compile(r"^(?:async\s+)?def\s+(\w+)", re.MULTILINE),
        re.compile(r"^class\s+(\w+)", re.MULTILINE),
    ],
    "javascript": [
        re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:export\s+)?class\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?\(", re.MULTILINE),
    ],
    "typescript": [
        re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:export\s+)?class\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:export\s+)?interface\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:export\s+)?type\s+(\w+)\s*=", re.MULTILINE),
        re.compile(r"^(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?\(", re.MULTILINE),
    ],
    "go": [
        re.compile(r"^func\s+(?:\(\w+\s+\*?\w+\)\s+)?(\w+)", re.MULTILINE),
        re.compile(r"^type\s+(\w+)\s+(?:struct|interface)", re.MULTILINE),
    ],
    "rust": [
        re.compile(r"^(?:pub\s+)?(?:async\s+)?fn\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:pub\s+)?struct\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:pub\s+)?enum\s+(\w+)", re.MULTILINE),
        re.compile(r"^(?:pub\s+)?trait\s+(\w+)", re.MULTILINE),
    ],
}


@dataclass
class FileSymbols:
    path: str
    language: str | None
    symbols: list[str] = field(default_factory=list)
    summary: str = ""


def extract_symbols(path: str, language: str | None, content: str) -> FileSymbols:
    symbols: list[str] = []

    if language and language in _PATTERNS:
        for pattern in _PATTERNS[language]:
            symbols.extend(pattern.findall(content))

    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for s in symbols:
        if s not in seen:
            seen.add(s)
            unique.append(s)

    summary = ""
    if unique:
        summary = f"{language} file with {len(unique)} symbol(s): {', '.join(unique[:20])}"
        if len(unique) > 20:
            summary += f" (+{len(unique) - 20} more)"

    return FileSymbols(path=path, language=language, symbols=unique, summary=summary)
