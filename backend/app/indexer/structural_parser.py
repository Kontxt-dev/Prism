"""Structural parser — AST-based symbol and import extraction.

Uses tree-sitter when grammars are installed; regex supplements imports and
unsupported languages. Single source of truth for fast-index structural data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from app.core.logging import get_logger
from app.indexer.import_resolver import resolve_import

logger = get_logger(__name__)

SymbolKind = Literal[
    "function", "class", "method", "interface", "type",
    "constant", "variable", "enum", "module",
]

PARSE_VERSION = 2


@dataclass
class Symbol:
    name: str
    kind: SymbolKind
    line: int = 0
    line_start: int = 0
    line_end: int = 0
    is_exported: bool = False
    parent: str | None = None
    signature: str | None = None

    def to_dict(self) -> dict:
        d: dict = {
            "name": self.name,
            "kind": self.kind,
            "line": self.line or self.line_start,
            "line_start": self.line_start or self.line,
            "line_end": self.line_end or self.line_start or self.line,
            "is_exported": self.is_exported,
        }
        if self.parent:
            d["parent"] = self.parent
        if self.signature:
            d["signature"] = self.signature[:200]
        return d


@dataclass
class ImportRef:
    module: str
    line: int = 0
    symbol: str | None = None
    resolved_path: str | None = None

    def to_dict(self) -> dict:
        d = {"module": self.module, "line": self.line}
        if self.symbol:
            d["symbol"] = self.symbol
        if self.resolved_path:
            d["resolved_path"] = self.resolved_path
        return d


@dataclass
class ParseResult:
    path: str
    language: str | None
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    domain: str | None = None
    summary: str = ""
    parse_version: int = PARSE_VERSION

    @property
    def symbol_names(self) -> list[str]:
        return [s.name for s in self.symbols]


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

_TS_LANGUAGES: dict[str, object] = {}


def _load_ts_languages() -> None:
    global _TS_LANGUAGES
    if _TS_LANGUAGES:
        return

    pairs = [
        ("python", "tree_sitter_python"),
        ("javascript", "tree_sitter_javascript"),
        ("typescript", "tree_sitter_typescript", "language_typescript"),
        ("tsx", "tree_sitter_typescript", "language_tsx"),
        ("go", "tree_sitter_go"),
        ("rust", "tree_sitter_rust"),
        ("java", "tree_sitter_java"),
        ("ruby", "tree_sitter_ruby"),
        ("php", "tree_sitter_php", "language_php"),
        ("c", "tree_sitter_c"),
        ("cpp", "tree_sitter_cpp"),
        ("kotlin", "tree_sitter_kotlin"),
    ]
    from tree_sitter import Language

    for entry in pairs:
        lang_key = entry[0]
        mod_name = entry[1]
        attr = entry[2] if len(entry) > 2 else "language"
        try:
            mod = __import__(mod_name, fromlist=[attr])
            fn = getattr(mod, attr)
            _TS_LANGUAGES[lang_key] = Language(fn())
        except (ImportError, AttributeError, TypeError):
            pass

    if "javascript" in _TS_LANGUAGES:
        _TS_LANGUAGES.setdefault("jsx", _TS_LANGUAGES["javascript"])
    if _TS_LANGUAGES:
        logger.info("structural_parser.grammars_loaded", languages=sorted(_TS_LANGUAGES.keys()))


_QUERY_STRINGS: dict[str, str] = {
    "python": """
        (function_definition name: (identifier) @name) @def
        (class_definition name: (identifier) @name) @class
        (decorated_definition definition: (function_definition name: (identifier) @name)) @def
        (decorated_definition definition: (class_definition name: (identifier) @name)) @class
    """,
    "javascript": """
        (function_declaration name: (identifier) @name) @def
        (class_declaration name: (identifier) @name) @class
        (method_definition name: (property_identifier) @name) @method
        (lexical_declaration (variable_declarator name: (identifier) @name value: (arrow_function))) @def
    """,
    "typescript": """
        (function_declaration name: (identifier) @name) @def
        (class_declaration name: (type_identifier) @name) @class
        (interface_declaration name: (type_identifier) @name) @interface
        (type_alias_declaration name: (type_identifier) @name) @type
        (method_definition name: (property_identifier) @name) @method
        (enum_declaration name: (identifier) @name) @enum
    """,
    "go": """
        (function_declaration name: (identifier) @name) @def
        (method_declaration name: (field_identifier) @name) @method
        (type_declaration (type_spec name: (type_identifier) @name)) @type
    """,
    "rust": """
        (function_item name: (identifier) @name) @def
        (struct_item name: (type_identifier) @name) @class
        (enum_item name: (type_identifier) @name) @enum
        (trait_item name: (type_identifier) @name) @interface
        (impl_item type: (type_identifier) @name) @type
    """,
    "java": """
        (class_declaration name: (identifier) @name) @class
        (interface_declaration name: (identifier) @name) @interface
        (method_declaration name: (identifier) @name) @method
        (enum_declaration name: (identifier) @name) @enum
    """,
    "ruby": """
        (method name: (identifier) @name) @method
        (class name: (constant) @name) @class
        (module name: (constant) @name) @module
    """,
    "php": """
        (function_definition name: (name) @name) @def
        (class_declaration name: (name) @name) @class
        (interface_declaration name: (name) @name) @interface
    """,
}

_KIND_FROM_CAPTURE = {
    "def": "function",
    "class": "class",
    "method": "method",
    "interface": "interface",
    "type": "type",
    "enum": "enum",
    "module": "module",
}

_REGEX_PATTERNS: dict[str, list[tuple[re.Pattern, SymbolKind, bool]]] = {
    "python": [
        (re.compile(r"^(?P<exp>async\s+def|def)\s+(?P<name>\w+)", re.MULTILINE), "function", False),
        (re.compile(r"^class\s+(?P<name>\w+)", re.MULTILINE), "class", False),
    ],
    "javascript": [
        (re.compile(r"^(?P<exp>export\s+)?(?:async\s+)?function\s+(?P<name>\w+)", re.MULTILINE), "function", True),
        (re.compile(r"^(?P<exp>export\s+)?class\s+(?P<name>\w+)", re.MULTILINE), "class", True),
        (re.compile(r"^(?P<exp>export\s+)?const\s+(?P<name>\w+)\s*=", re.MULTILINE), "constant", True),
    ],
    "typescript": [
        (re.compile(r"^(?P<exp>export\s+)?(?:async\s+)?function\s+(?P<name>\w+)", re.MULTILINE), "function", True),
        (re.compile(r"^(?P<exp>export\s+)?class\s+(?P<name>\w+)", re.MULTILINE), "class", True),
        (re.compile(r"^(?P<exp>export\s+)?interface\s+(?P<name>\w+)", re.MULTILINE), "interface", True),
        (re.compile(r"^(?P<exp>export\s+)?type\s+(?P<name>\w+)\s*=", re.MULTILINE), "type", True),
        (re.compile(r"^(?P<exp>export\s+)?enum\s+(?P<name>\w+)", re.MULTILINE), "enum", True),
    ],
    "go": [
        (re.compile(r"^func\s+(?:\([^)]+\)\s+)?(?P<name>\w+)", re.MULTILINE), "function", False),
        (re.compile(r"^type\s+(?P<name>\w+)\s+struct", re.MULTILINE), "class", False),
        (re.compile(r"^type\s+(?P<name>\w+)\s+interface", re.MULTILINE), "interface", False),
    ],
    "rust": [
        (re.compile(r"^(?P<exp>pub\s+)?(?:async\s+)?fn\s+(?P<name>\w+)", re.MULTILINE), "function", True),
        (re.compile(r"^(?P<exp>pub\s+)?struct\s+(?P<name>\w+)", re.MULTILINE), "class", True),
        (re.compile(r"^(?P<exp>pub\s+)?enum\s+(?P<name>\w+)", re.MULTILINE), "enum", True),
        (re.compile(r"^(?P<exp>pub\s+)?trait\s+(?P<name>\w+)", re.MULTILINE), "interface", True),
    ],
    "java": [
        (re.compile(r"(?:public|protected|private)?\s*(?:class|interface|enum)\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"(?:public|protected|private)[\w\s<>,\[\]]+\s+(?P<name>\w+)\s*\(", re.MULTILINE), "method", False),
    ],
    "kotlin": [
        (re.compile(r"(?:data\s+)?class\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"(?:suspend\s+)?fun\s+(?P<name>\w+)", re.MULTILINE), "function", False),
        (re.compile(r"interface\s+(?P<name>\w+)", re.MULTILINE), "interface", False),
    ],
    "ruby": [
        (re.compile(r"^class\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"^module\s+(?P<name>\w+)", re.MULTILINE), "module", False),
        (re.compile(r"^\s*def\s+(?P<name>\w+)", re.MULTILINE), "method", False),
        (re.compile(r"^def\s+(?P<name>\w+)", re.MULTILINE), "function", False),
    ],
    "php": [
        (re.compile(r"function\s+(?P<name>\w+)", re.MULTILINE), "function", False),
        (re.compile(r"class\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"interface\s+(?P<name>\w+)", re.MULTILINE), "interface", False),
    ],
    "csharp": [
        (re.compile(r"(?:public|private|protected|internal)?\s*(?:class|interface|struct|enum)\s+(?P<name>\w+)", re.MULTILINE), "class", False),
    ],
    "swift": [
        (re.compile(r"(?:public|private|internal)?\s*(?:class|struct|enum|protocol)\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"func\s+(?P<name>\w+)", re.MULTILINE), "function", False),
    ],
    "c": [
        (re.compile(r"^(?:static\s+)?(?:\w+\s+)+(?P<name>\w+)\s*\(", re.MULTILINE), "function", False),
        (re.compile(r"^typedef\s+struct\s+(?P<name>\w+)", re.MULTILINE), "type", False),
    ],
    "cpp": [
        (re.compile(r"^class\s+(?P<name>\w+)", re.MULTILINE), "class", False),
        (re.compile(r"^(?:\w+\s+)+(?P<name>\w+)\s*\(", re.MULTILINE), "function", False),
    ],
    "shell": [
        (re.compile(r"^(?P<name>\w+)\s*\(\)\s*\{", re.MULTILINE), "function", False),
    ],
}


def classify_domain(path: str) -> str | None:
    for pattern, domain in _DOMAIN_PATTERNS:
        if pattern.search("/" + path.replace("\\", "/")):
            return domain
    return None


def _parse_with_tree_sitter(path: str, language: str, content: bytes) -> list[Symbol] | None:
    _load_ts_languages()
    ts_lang = _TS_LANGUAGES.get(language)
    if ts_lang is None:
        return None

    query_str = _QUERY_STRINGS.get(language)
    if not query_str:
        return None

    try:
        from tree_sitter import Parser, Query, QueryCursor

        parser = Parser(ts_lang)
        tree = parser.parse(content)
        query = Query(ts_lang, query_str)
        cursor = QueryCursor()

        symbols: list[Symbol] = []
        seen: set[str] = set()
        text = content.decode("utf-8", errors="ignore")
        lines = text.splitlines()

        for _pattern_idx, captures in cursor.matches(query, tree.root_node):
            name_nodes = captures.get("name", [])
            kind_capture = None
            for cap_name, nodes in captures.items():
                if cap_name in _KIND_FROM_CAPTURE and nodes:
                    kind_capture = cap_name
                    break

            for name_node in name_nodes:
                name = name_node.text.decode("utf-8", errors="ignore")
                if not name or name in seen:
                    continue
                seen.add(name)
                kind = _KIND_FROM_CAPTURE.get(kind_capture or "def", "function")  # type: ignore[assignment]
                line_start = name_node.start_point[0] + 1
                line_end = name_node.end_point[0] + 1
                sig = None
                if 0 <= line_start - 1 < len(lines):
                    sig = lines[line_start - 1].strip()[:200]
                symbols.append(
                    Symbol(
                        name=name,
                        kind=kind,
                        line=line_start,
                        line_start=line_start,
                        line_end=line_end,
                        signature=sig,
                    )
                )
        return symbols if symbols else None
    except Exception as e:
        logger.debug("structural_parser.ts_error", path=path, error=str(e))
        return None


def _parse_symbols_regex(path: str, language: str | None, content: str) -> list[Symbol]:
    symbols: list[Symbol] = []
    if not language or language not in _REGEX_PATTERNS:
        return symbols

    seen: set[str] = set()
    for pattern, kind, check_export in _REGEX_PATTERNS[language]:
        for match in pattern.finditer(content):
            name = match.group("name")
            if not name or name in seen:
                continue
            seen.add(name)
            line = content[: match.start()].count("\n") + 1
            is_exported = False
            if check_export:
                exp = match.groupdict().get("exp") or ""
                is_exported = "export" in exp or "pub" in exp
            line_text = content.splitlines()[line - 1] if line <= len(content.splitlines()) else ""
            symbols.append(
                Symbol(
                    name=name,
                    kind=kind,
                    line=line,
                    line_start=line,
                    line_end=line,
                    is_exported=is_exported,
                    signature=line_text.strip()[:200] or None,
                )
            )
    return symbols


def _extract_imports(path: str, language: str | None, content: str) -> list[ImportRef]:
    imports: list[ImportRef] = []
    seen: set[str] = set()

    if language == "python":
        for match in re.finditer(
            r"^(?:from\s+([\w.]+)\s+import\s+([\w.,\s*]+)|import\s+([\w.]+))",
            content,
            re.MULTILINE,
        ):
            line = content[: match.start()].count("\n") + 1
            if match.group(1):
                module = match.group(1)
                symbols_raw = match.group(2) or ""
                for sym in re.findall(r"\b(\w+)\b", symbols_raw):
                    if sym in ("as", "from", "import"):
                        continue
                    key = f"{module}:{sym}"
                    if key not in seen:
                        seen.add(key)
                        imports.append(ImportRef(module=module, line=line, symbol=sym))
            elif match.group(3):
                module = match.group(3).split(" as ")[0].strip()
                if module not in seen:
                    seen.add(module)
                    imports.append(ImportRef(module=module, line=line))

    elif language in ("javascript", "typescript", "jsx", "tsx"):
        for match in re.finditer(
            r"""import\s+(?:type\s+)?(?:(\w+)|(?:\{([^}]+)\})|(?:\*\s+as\s+(\w+)))\s+from\s+['"]([^'"]+)['"]""",
            content,
        ):
            line = content[: match.start()].count("\n") + 1
            module = match.group(4)
            if match.group(1):
                imports.append(ImportRef(module=module, line=line, symbol=match.group(1)))
            elif match.group(2):
                for sym in re.findall(r"\b(\w+)\b", match.group(2)):
                    imports.append(ImportRef(module=module, line=line, symbol=sym))
            elif match.group(3):
                imports.append(ImportRef(module=module, line=line, symbol=match.group(3)))
            else:
                imports.append(ImportRef(module=module, line=line))
        for match in re.finditer(r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""", content):
            line = content[: match.start()].count("\n") + 1
            module = match.group(1)
            imports.append(ImportRef(module=module, line=line))

    elif language == "go":
        for match in re.finditer(r'"([^"]+)"', content):
            mod = match.group(1)
            if "/" in mod or "." in mod:
                line = content[: match.start()].count("\n") + 1
                if mod not in seen:
                    seen.add(mod)
                    imports.append(ImportRef(module=mod, line=line))

    elif language == "rust":
        for match in re.finditer(r"^use\s+([\w:]+)", content, re.MULTILINE):
            line = content[: match.start()].count("\n") + 1
            mod = match.group(1).rstrip(";")
            if mod not in seen:
                seen.add(mod)
                imports.append(ImportRef(module=mod, line=line))

    elif language == "java":
        for match in re.finditer(r"^import\s+(?:static\s+)?([\w.]+)", content, re.MULTILINE):
            line = content[: match.start()].count("\n") + 1
            mod = match.group(1).rstrip(";")
            imports.append(ImportRef(module=mod, line=line))

    elif language == "kotlin":
        for match in re.finditer(r"^import\s+([\w.]+)", content, re.MULTILINE):
            line = content[: match.start()].count("\n") + 1
            imports.append(ImportRef(module=match.group(1), line=line))

    elif language == "ruby":
        for match in re.finditer(r"^require(?:_relative)?\s+['\"]([^'\"]+)['\"]", content, re.MULTILINE):
            line = content[: match.start()].count("\n") + 1
            imports.append(ImportRef(module=match.group(1), line=line))

    elif language == "php":
        for match in re.finditer(r"(?:use|require(?:_once)?|include(?:_once)?)\s+['\"]?([^;'\"]+)", content):
            line = content[: match.start()].count("\n") + 1
            imports.append(ImportRef(module=match.group(1).strip(), line=line))

    return imports


def parse_file(
    path: str,
    language: str | None,
    content: bytes,
    *,
    all_paths: set[str] | None = None,
) -> ParseResult:
    """Parse a file and return structural information."""
    result = ParseResult(path=path.replace("\\", "/"), language=language)
    result.domain = classify_domain(result.path)

    if not content:
        return result

    text = content.decode("utf-8", errors="ignore")
    lang = language
    if lang == "jsx":
        lang = "javascript"
    elif lang == "tsx":
        lang = "typescript"

    ts_symbols = _parse_with_tree_sitter(result.path, lang or "", content) if lang else None
    if ts_symbols:
        result.symbols = ts_symbols
    else:
        result.symbols = _parse_symbols_regex(result.path, language, text)

    result.imports = _extract_imports(result.path, language, text)

    if all_paths:
        from app.indexer.import_resolver import build_path_index

        idx = build_path_index(all_paths)
        for imp in result.imports:
            imp.resolved_path = resolve_import(
                imp.module,
                result.path,
                language,
                idx,
                all_paths,
            )

    if result.symbols:
        kinds: dict[str, int] = {}
        for s in result.symbols:
            kinds[s.kind] = kinds.get(s.kind, 0) + 1
        kind_str = ", ".join(f"{v} {k}(s)" for k, v in sorted(kinds.items()))
        names_preview = ", ".join(s.name for s in result.symbols[:12])
        if len(result.symbols) > 12:
            names_preview += f" (+{len(result.symbols) - 12} more)"
        imp_count = len(result.imports)
        imp_note = f", {imp_count} imports" if imp_count else ""
        result.summary = (
            f"{language or 'file'} • {result.domain or 'general'} • "
            f"{kind_str}{imp_note}: {names_preview}"
        )
    elif result.domain:
        result.summary = f"{language or 'file'} • {result.domain}"

    return result


def symbols_to_json(symbols: list[Symbol]) -> dict | None:
    if not symbols:
        return None
    return {"symbols": [s.to_dict() for s in symbols], "version": PARSE_VERSION}


def imports_to_json(imports: list[ImportRef]) -> dict | None:
    if not imports:
        return None
    return {"imports": [i.to_dict() for i in imports], "version": PARSE_VERSION}
