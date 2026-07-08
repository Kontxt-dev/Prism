"""Legacy symbol extractor — delegates to structural_parser for consistency."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.indexer.structural_parser import parse_file


@dataclass
class FileSymbols:
    path: str
    language: str | None
    symbols: list[str] = field(default_factory=list)
    summary: str = ""


def extract_symbols(path: str, language: str | None, content: str) -> FileSymbols:
    result = parse_file(path, language, content.encode("utf-8", errors="ignore"))
    return FileSymbols(
        path=path,
        language=language,
        symbols=result.symbol_names,
        summary=result.summary,
    )
