"""Structural parser — extracts symbols from source files.

Attempts to use tree-sitter for accurate AST-based extraction.
Falls back to the regex extractor if tree-sitter grammars are not installed.

Supported languages via tree-sitter:
    python, javascript, typescript, go, rust (if grammars are installed)

Install grammars (optional, enables higher accuracy):
    pip install tree-sitter-python tree-sitter-javascript tree-sitter-typescript tree-sitter-go
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from app.core.logging import get_logger

logger = get_logger(__name__)

# ── Data types ────────────────────────────────────────────────────────────────

SymbolKind = Literal["function", "class", "method", "interface", "type", "constant", "variable"]


@dataclass
class Symbol:
    name: str
    kind: SymbolKind
    line: int = 0
    is_exported: bool = False


@dataclass
class ParseResult:
    path: str
    language: str | None
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    domain: str | None = None
    summary: str = ""

    @property
    def symbol_names(self) -> list[str]:
        return [s.name for s in self.symbols]


# ── Domain classifier ─────────────────────────────────────────────────────────

_DOMAIN_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"/(api|routes?|endpoints?|views?)/", re.I), "api"),
    (re.compile(r"/(models?|entities|schema|orm)/", re.I), "model"),
    (re.compile(r"/(services?|usecases?|business)/", re.I), "service"),
    (re.compile(r"/(repos?|repositories|data_access)/", re.I), "repository"),
    (re.compile(r"/(tests?|specs?|__tests__)/", re.I), "test"),
    (re.compile(r"/(migrations?|alembic)/", re.I), "migration"),
    (re.compile(r"/(components?|pages?|layouts?|app)/", re.I), "frontend"),
    (re.compile(r"/(utils?|helpers?|lib|tools)/", re.I), "util"),
    (re.compile(r"/(config|settings?|env)/", re.I), "config"),
    (re.compile(r"/(middleware|decorators?|hooks?)/", re.I), "middleware"),
    (re.compile(r"/(tasks?|workers?|jobs?|queues?)/", re.I), "worker"),
    (re.compile(r"/(infra|infrastructure|cloud)/", re.I), "infrastructure"),
]


def classify_domain(path: str) -> str | None:
    for pattern, domain in _DOMAIN_PATTERNS:
        if pattern.search("/" + path):
            return domain
    return None


# ── Tree-sitter extraction (optional) ─────────────────────────────────────────

_TS_LANGUAGES: dict[str, object] = {}


def _load_ts_languages() -> None:
    """Lazy-load tree-sitter language grammars."""
    global _TS_LANGUAGES
    if _TS_LANGUAGES:
        return

    _langs: dict[str, object] = {}
    try:
        import tree_sitter_python as tspython
        from tree_sitter import Language
        _langs["python"] = Language(tspython.language())
    except ImportError:
        pass

    try:
        import tree_sitter_javascript as tsjs
        from tree_sitter import Language
        _langs["javascript"] = Language(tsjs.language())
        _langs["jsx"] = Language(tsjs.language())
    except ImportError:
        pass

    try:
        import tree_sitter_typescript as tsts
        from tree_sitter import Language
        _langs["typescript"] = Language(tsts.language_typescript())
        _langs["tsx"] = Language(tsts.language_tsx())
    except ImportError:
        pass

    try:
        import tree_sitter_go as tsgo
        from tree_sitter import Language
        _langs["go"] = Language(tsgo.language())
    except ImportError:
        pass

    try:
        import tree_sitter_rust as tsrust
        from tree_sitter import Language
        _langs["rust"] = Language(tsrust.language())
    except ImportError:
        pass

    _TS_LANGUAGES = _langs
    if _langs:
        logger.debug("structural_parser.tree_sitter_loaded", languages=list(_langs.keys()))


_QUERY_STRINGS: dict[str, str] = {
    "python": """
        (function_definition name: (identifier) @name) @func
        (class_definition name: (identifier) @name) @class
        (decorated_definition definition: (function_definition name: (identifier) @name)) @func
        (decorated_definition definition: (class_definition name: (identifier) @name)) @class
    """,
    "javascript": """
        (function_declaration name: (identifier) @name) @func
        (class_declaration name: (identifier) @name) @class
        (method_definition name: (property_identifier) @name) @method
        (arrow_function) @func
    """,
    "typescript": """
        (function_declaration name: (identifier) @name) @func
        (class_declaration name: (type_identifier) @name) @class
        (interface_declaration name: (type_identifier) @name) @interface
        (type_alias_declaration name: (type_identifier) @name) @type
        (method_definition name: (property_identifier) @name) @method
    """,
    "go": """
        (function_declaration name: (identifier) @name) @func
        (method_declaration name: (field_identifier) @name) @method
        (type_declaration (type_spec name: (type_identifier) @name)) @type
    """,
    "rust": """
        (function_item name: (identifier) @name) @func
        (struct_item name: (type_identifier) @name) @struct
        (enum_item name: (type_identifier) @name) @enum
        (trait_item name: (type_identifier) @name) @trait
        (impl_item) @impl
    """,
}


def _parse_with_tree_sitter(
    path: str, language: str, content: bytes
) -> list[Symbol] | None:
    """Return symbols via tree-sitter, or None if grammar not available."""
    _load_ts_languages()
    ts_lang = _TS_LANGUAGES.get(language)
    if ts_lang is None:
        return None

    try:
        from tree_sitter import Parser

        parser = Parser(ts_lang)
        tree = parser.parse(content)
        query_str = _QUERY_STRINGS.get(language, "")
        if not query_str:
            return None

        query = ts_lang.query(query_str)
        captures = query.captures(tree.root_node)

        symbols: list[Symbol] = []
        seen: set[str] = set()

        for node, capture_name in captures.items() if isinstance(captures, dict) else captures:
            if capture_name == "name" and node.type == "identifier":
                name = node.text.decode("utf-8", errors="ignore")
                if name and name not in seen:
                    seen.add(name)
                    kind = _capture_to_kind(capture_name)
                    symbols.append(Symbol(name=name, kind=kind, line=node.start_point[0]))

        return symbols
    except Exception as e:
        logger.debug("structural_parser.ts_error", path=path, error=str(e))
        return None


def _capture_to_kind(capture_name: str) -> SymbolKind:
    mapping = {
        "func": "function",
        "class": "class",
        "method": "method",
        "interface": "interface",
        "type": "type",
        "struct": "class",
        "enum": "type",
        "trait": "interface",
    }
    return mapping.get(capture_name, "function")  # type: ignore[return-value]


# ── Regex fallback ────────────────────────────────────────────────────────────

_REGEX_PATTERNS: dict[str, list[tuple[re.Pattern, SymbolKind]]] = {
    "python": [
        (re.compile(r"^(?:async\s+)?def\s+(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^class\s+(\w+)", re.MULTILINE), "class"),
    ],
    "javascript": [
        (re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^(?:export\s+)?class\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?\(", re.MULTILINE), "function"),
    ],
    "typescript": [
        (re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^(?:export\s+)?class\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^(?:export\s+)?interface\s+(\w+)", re.MULTILINE), "interface"),
        (re.compile(r"^(?:export\s+)?type\s+(\w+)\s*=", re.MULTILINE), "type"),
        (re.compile(r"^(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?\(", re.MULTILINE), "function"),
    ],
    "go": [
        (re.compile(r"^func\s+(?:\(\w+\s+\*?\w+\)\s+)?(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^type\s+(\w+)\s+struct", re.MULTILINE), "class"),
        (re.compile(r"^type\s+(\w+)\s+interface", re.MULTILINE), "interface"),
    ],
    "rust": [
        (re.compile(r"^(?:pub\s+)?(?:async\s+)?fn\s+(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^(?:pub\s+)?struct\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^(?:pub\s+)?enum\s+(\w+)", re.MULTILINE), "type"),
        (re.compile(r"^(?:pub\s+)?trait\s+(\w+)", re.MULTILINE), "interface"),
    ],
    "java": [
        (re.compile(r"^(?:public|protected|private|static|final|\s)*\s+(?:class|interface|enum)\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^\s+(?:public|protected|private)[\w\s<>[\],]+\s+(\w+)\s*\(", re.MULTILINE), "function"),
    ],
    "kotlin": [
        (re.compile(r"^(?:data\s+)?class\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^(?:suspend\s+)?fun\s+(\w+)", re.MULTILINE), "function"),
        (re.compile(r"^interface\s+(\w+)", re.MULTILINE), "interface"),
    ],
    "ruby": [
        (re.compile(r"^class\s+(\w+)", re.MULTILINE), "class"),
        (re.compile(r"^  def\s+(\w+)", re.MULTILINE), "method"),
        (re.compile(r"^def\s+(\w+)", re.MULTILINE), "function"),
    ],
}

_IMPORT_PATTERNS: dict[str, re.Pattern] = {
    "python": re.compile(r"^(?:from\s+(\S+)\s+import|import\s+(\S+))", re.MULTILINE),
    "javascript": re.compile(r"^import\s+.*?from\s+['\"](.+?)['\"]", re.MULTILINE),
    "typescript": re.compile(r"^import\s+.*?from\s+['\"](.+?)['\"]", re.MULTILINE),
    "go": re.compile(r'"([^"]+/[^"]+)"'),
    "rust": re.compile(r"^use\s+([\w:]+)", re.MULTILINE),
}


def _parse_with_regex(path: str, language: str | None, content: str) -> tuple[list[Symbol], list[str]]:
    symbols: list[Symbol] = []
    imports: list[str] = []

    if language and language in _REGEX_PATTERNS:
        seen: set[str] = set()
        for pattern, kind in _REGEX_PATTERNS[language]:
            for match in pattern.finditer(content):
                name = match.group(1)
                if name not in seen:
                    seen.add(name)
                    line = content[:match.start()].count("\n")
                    symbols.append(Symbol(name=name, kind=kind, line=line))

    if language and language in _IMPORT_PATTERNS:
        for match in _IMPORT_PATTERNS[language].finditer(content):
            imp = match.group(1) or match.group(2) if match.lastindex and match.lastindex > 1 else match.group(1)
            if imp:
                imports.append(imp)

    return symbols, imports


# ── Public API ────────────────────────────────────────────────────────────────


def parse_file(path: str, language: str | None, content: bytes) -> ParseResult:
    """Parse a file and return its structural information.

    Uses tree-sitter if available, falls back to regex.
    """
    result = ParseResult(path=path, language=language)
    result.domain = classify_domain(path)

    if not content:
        return result

    # Try tree-sitter first
    if language:
        ts_symbols = _parse_with_tree_sitter(path, language, content)
        if ts_symbols is not None:
            result.symbols = ts_symbols
        else:
            text = content.decode("utf-8", errors="ignore")
            regex_symbols, imports = _parse_with_regex(path, language, text)
            result.symbols = regex_symbols
            result.imports = imports
    else:
        text = content.decode("utf-8", errors="ignore")
        _, result.imports = _parse_with_regex(path, language, text)

    # Build a compact summary
    if result.symbols:
        kinds = {}
        for s in result.symbols:
            kinds[s.kind] = kinds.get(s.kind, 0) + 1
        kind_str = ", ".join(f"{v} {k}(s)" for k, v in sorted(kinds.items()))
        names_preview = ", ".join(s.name for s in result.symbols[:10])
        if len(result.symbols) > 10:
            names_preview += f" (+{len(result.symbols) - 10} more)"
        result.summary = (
            f"{language or 'file'} • {result.domain or 'general'} • "
            f"{kind_str}: {names_preview}"
        )
    elif result.domain:
        result.summary = f"{language or 'file'} • {result.domain}"

    return result
