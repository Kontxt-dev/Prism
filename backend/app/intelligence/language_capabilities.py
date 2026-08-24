"""Language capability registry for honest precise/structural/document tiers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.intelligence.scanner import LANGUAGE_EXTENSIONS

# Languages with first-class tree-sitter handlers (always available).
STRUCTURAL_CORE = frozenset({"python", "javascript", "typescript", "go"})

# Optional grammars loaded lazily when packages are present.
STRUCTURAL_OPTIONAL = frozenset({"rust", "java", "ruby", "php", "c", "cpp"})

# Detected by scanner but not currently parsed by TreeSitterParser handlers.
DETECTED_ONLY = frozenset({"csharp", "kotlin", "scala"})

# Document / config languages (Tier D — inventory + chunked, not structural).
# Keep in sync with scanner LANGUAGE_EXTENSIONS / DOCUMENT_BASENAMES + document_chunks.
DOCUMENT_EXTENSIONS: dict[str, str] = {
    ".md": "markdown",
    ".rst": "restructuredtext",
    ".txt": "text",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".xml": "xml",
    ".sql": "sql",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".tf": "terraform",
    ".proto": "protobuf",
    ".graphql": "graphql",
    ".gql": "graphql",
    # Real .env files are excluded by secret_gate — do not treat as indexable docs.
}

DOCUMENT_LANGUAGES = frozenset(
    {
        *DOCUMENT_EXTENSIONS.values(),
        "dockerfile",
        "makefile",
        "cmake",
    }
)


@dataclass(frozen=True)
class LanguageCapability:
    language: str
    tier: str  # precise | structural | document | detected | unsupported
    parser_available: bool
    scip_supported: bool
    notes: str = ""


def _available_structural_languages() -> set[str]:
    available = set(STRUCTURAL_CORE)
    try:
        from app.intelligence.parser import TreeSitterParser

        parser = TreeSitterParser()
        available.update(parser._languages.keys())
    except Exception:
        pass
    return available


def capability_for_language(
    language: str | None,
    *,
    has_scip_index: bool = False,
) -> LanguageCapability:
    lang = (language or "").lower().strip()
    if not lang:
        return LanguageCapability(
            language="unknown",
            tier="unsupported",
            parser_available=False,
            scip_supported=False,
            notes="No language detected",
        )

    available = _available_structural_languages()
    scip_langs = {
        "go",
        "typescript",
        "javascript",
        "python",
        "java",
        "kotlin",
        "scala",
        "c",
        "cpp",
        "csharp",
        "rust",
        "ruby",
        "php",
    }

    if lang in available:
        if has_scip_index and lang in scip_langs:
            return LanguageCapability(
                language=lang,
                tier="precise",
                parser_available=True,
                scip_supported=True,
                notes="Compiler/SCIP index present; tree-sitter is fallback only",
            )
        return LanguageCapability(
            language=lang,
            tier="structural",
            parser_available=True,
            scip_supported=lang in scip_langs,
            notes="Tree-sitter structural indexing; SCIP precise tier when an index is published",
        )
    if lang in DETECTED_ONLY:
        return LanguageCapability(
            language=lang,
            tier="detected",
            parser_available=False,
            scip_supported=lang in scip_langs,
            notes="Detected by scanner but no tree-sitter handler yet",
        )
    if lang in DOCUMENT_LANGUAGES:
        return LanguageCapability(
            language=lang,
            tier="document",
            parser_available=False,
            scip_supported=False,
            notes="Document/config coverage only (not structural)",
        )
    return LanguageCapability(
        language=lang,
        tier="unsupported",
        parser_available=False,
        scip_supported=False,
        notes="Not in scanner language map",
    )


def list_global_capabilities() -> list[dict[str, Any]]:
    languages = sorted(
        set(LANGUAGE_EXTENSIONS.values())
        | DOCUMENT_LANGUAGES
        | STRUCTURAL_CORE
        | STRUCTURAL_OPTIONAL
        | DETECTED_ONLY
    )
    return [
        {
            "language": cap.language,
            "tier": cap.tier,
            "parser_available": cap.parser_available,
            "scip_supported": cap.scip_supported,
            "notes": cap.notes,
        }
        for cap in (capability_for_language(lang) for lang in languages)
    ]


def project_language_capabilities(
    *,
    file_rows: list[dict[str, Any]],
    symbol_rows: list[dict[str, Any]] | None = None,
    chunk_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute per-language coverage for an indexed project."""
    by_lang: dict[str, dict[str, Any]] = {}
    for row in file_rows:
        lang = (row.get("language") or "unknown").lower()
        entry = by_lang.setdefault(
            lang,
            {
                "language": lang,
                "file_count": 0,
                "symbol_count": 0,
                "parse_error_estimate": 0,
                "non_empty_lines": 0,
                "covered_non_empty_lines": 0,
            },
        )
        entry["file_count"] += 1

    symbol_rows = symbol_rows or []
    chunk_rows = chunk_rows or []
    # Map symbols via file path language when available.
    lang_by_path = {
        str(r.get("path") or "").replace("\\", "/"): (r.get("language") or "unknown").lower()
        for r in file_rows
    }
    symbols_by_path: dict[str, list[dict[str, Any]]] = {}
    for sym in symbol_rows:
        path = str(sym.get("file_path") or "").replace("\\", "/")
        lang = lang_by_path.get(path, "unknown")
        entry = by_lang.setdefault(
            lang,
            {
                "language": lang,
                "file_count": 0,
                "symbol_count": 0,
                "parse_error_estimate": 0,
                "non_empty_lines": 0,
                "covered_non_empty_lines": 0,
            },
        )
        entry["symbol_count"] += 1
        symbols_by_path.setdefault(path, []).append(sym)

    chunks_by_path: dict[str, list[dict[str, Any]]] = {}
    for chunk in chunk_rows:
        path = str(chunk.get("file_path") or "").replace("\\", "/")
        chunks_by_path.setdefault(path, []).append(chunk)

    # Real line coverage from symbol + chunk spans (module symbols ignored by helpers).
    from app.intelligence.chunks import compute_line_coverage

    for path, path_syms in symbols_by_path.items():
        lang = lang_by_path.get(path, "unknown")
        entry = by_lang.get(lang)
        if entry is None:
            continue
        # Approximate non-empty coverage using claimed spans when source unavailable.
        max_end = max((int(s.get("end_line") or 1) for s in path_syms), default=1)
        fake_source = "\n".join("x" for _ in range(max_end))
        cov = compute_line_coverage(
            source=fake_source,
            symbols=path_syms,
            chunks=chunks_by_path.get(path),
        )
        entry["non_empty_lines"] += int(cov["non_empty_lines"])
        entry["covered_non_empty_lines"] += int(cov["covered_non_empty_lines"])

    # Paths with only residual chunks (no symbols) still contribute coverage.
    for path, path_chunks in chunks_by_path.items():
        if path in symbols_by_path:
            continue
        lang = lang_by_path.get(path, "unknown")
        entry = by_lang.setdefault(
            lang,
            {
                "language": lang,
                "file_count": 0,
                "symbol_count": 0,
                "parse_error_estimate": 0,
                "non_empty_lines": 0,
                "covered_non_empty_lines": 0,
            },
        )
        max_end = max((int(c.get("end_line") or 1) for c in path_chunks), default=1)
        fake_source = "\n".join("x" for _ in range(max_end))
        cov = compute_line_coverage(source=fake_source, symbols=[], chunks=path_chunks)
        entry["non_empty_lines"] += int(cov["non_empty_lines"])
        entry["covered_non_empty_lines"] += int(cov["covered_non_empty_lines"])

    languages: list[dict[str, Any]] = []
    for lang, stats in sorted(by_lang.items()):
        cap = capability_for_language(lang)
        file_count = int(stats["file_count"])
        symbol_count = int(stats["symbol_count"])
        # Heuristic: structural languages with files but zero symbols likely failed parse.
        parse_error_estimate = 0
        if cap.parser_available and file_count > 0 and symbol_count == 0:
            parse_error_estimate = file_count
        non_empty = int(stats.get("non_empty_lines") or 0)
        covered = int(stats.get("covered_non_empty_lines") or 0)
        line_coverage = (covered / non_empty) if non_empty else (1.0 if file_count else 0.0)
        # Prefer real line coverage; fall back to symbol-density proxy.
        coverage = line_coverage if non_empty or covered else 0.0
        if non_empty == 0 and file_count > 0:
            coverage = min(1.0, symbol_count / max(1.0, file_count * 3.0))
            if not cap.parser_available:
                coverage = 0.0
        languages.append(
            {
                "language": lang,
                "tier": cap.tier,
                "parser_available": cap.parser_available,
                "scip_supported": cap.scip_supported,
                "notes": cap.notes,
                "file_count": file_count,
                "symbol_count": symbol_count,
                "symbol_span_coverage": round(coverage, 3),
                "line_coverage": round(line_coverage, 4) if non_empty else None,
                "covered_non_empty_lines": covered,
                "non_empty_lines": non_empty,
                "parse_error_estimate": parse_error_estimate,
            }
        )

    return {
        "languages": languages,
        "registry": list_global_capabilities(),
    }
