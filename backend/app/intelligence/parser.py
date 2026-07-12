from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tree_sitter_go as ts_go
import tree_sitter_javascript as ts_js
import tree_sitter_python as ts_py
import tree_sitter_typescript as ts_ts
from tree_sitter import Language, Node, Parser

from app.core.enums import EdgeConfidence
from app.intelligence.callgraph import (
    build_label_index,
    extract_calls_generic,
    extract_calls_go,
    extract_calls_js,
    extract_calls_python,
)
from app.intelligence.hashing import sha256_text

# Optional language grammars — loaded lazily
_EXTRA_LANGS: dict[str, Any] = {}


def _load_extra_language(name: str, module_name: str, attr: str = "language") -> Language | None:
    if name in _EXTRA_LANGS:
        return _EXTRA_LANGS[name]
    try:
        import importlib

        mod = importlib.import_module(module_name)
        lang_fn = getattr(mod, attr)
        lang = Language(lang_fn() if callable(lang_fn) else lang_fn)
        _EXTRA_LANGS[name] = lang
        return lang
    except Exception:
        return None


@dataclass(frozen=True)
class ParsedSymbol:
    kind: str
    name: str
    qualified_name: str
    start_line: int
    end_line: int
    signature: str
    docstring: str | None
    signature_hash: str


@dataclass
class ParsedFile:
    path: str
    language: str
    imports: list[str] = field(default_factory=list)
    symbols: list[ParsedSymbol] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    contains: list[tuple[str, str]] = field(default_factory=list)
    inherits: list[tuple[str, str]] = field(default_factory=list)


def _node_text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _first_line_signature(source: bytes, node: Node, max_len: int = 240) -> str:
    text = _node_text(source, node)
    line = text.split("\n", 1)[0].strip()
    if len(line) > max_len:
        return line[: max_len - 3] + "..."
    return line


def _docstring_from_body(source: bytes, body_node: Node | None) -> str | None:
    if body_node is None or body_node.child_count == 0:
        return None
    first = body_node.child(0)
    if first.type not in {"expression_statement", "string"}:
        return None
    if first.type == "expression_statement" and first.child_count > 0:
        first = first.child(0)
    if first.type != "string":
        return None
    text = _node_text(source, first).strip()
    for quote in ('"""', "'''", '"', "'"):
        if text.startswith(quote) and text.endswith(quote):
            text = text[len(quote) : -len(quote)]
            break
    return text.strip() or None


def _add_symbol(
    parsed: ParsedFile,
    *,
    kind: str,
    name: str,
    qname: str,
    node: Node,
    source: bytes,
    docstring: str | None = None,
) -> ParsedSymbol:
    signature = _first_line_signature(source, node)
    sym = ParsedSymbol(
        kind=kind,
        name=name,
        qualified_name=qname,
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        signature=signature,
        docstring=docstring,
        signature_hash=sha256_text(signature),
    )
    parsed.symbols.append(sym)
    return sym


class TreeSitterParser:
    def __init__(self) -> None:
        self._parsers: dict[str, Parser] = {}
        self._languages: dict[str, Language] = {
            "python": Language(ts_py.language()),
            "javascript": Language(ts_js.language()),
            "typescript": Language(ts_ts.language_typescript()),
            "go": Language(ts_go.language()),
        }
        for lang, mod in [
            ("rust", "tree_sitter_rust"),
            ("java", "tree_sitter_java"),
            ("ruby", "tree_sitter_ruby"),
            ("php", "tree_sitter_php"),
            ("c", "tree_sitter_c"),
            ("cpp", "tree_sitter_cpp"),
        ]:
            loaded = _load_extra_language(lang, mod)
            if loaded:
                self._languages[lang] = loaded

    def _get_parser(self, language: str) -> Parser | None:
        if language not in self._languages:
            return None
        if language not in self._parsers:
            self._parsers[language] = Parser(self._languages[language])
        return self._parsers[language]

    def parse_file(self, path: str, language: str, source_text: str) -> ParsedFile:
        parser = self._get_parser(language)
        if parser is None:
            return ParsedFile(path=path, language=language)

        source = source_text.encode("utf-8")
        tree = parser.parse(source)
        root = tree.root_node

        dispatch = {
            "python": self._parse_python,
            "javascript": self._parse_js,
            "typescript": self._parse_js,
            "go": self._parse_go,
            "rust": self._parse_rust,
            "java": self._parse_java,
            "ruby": self._parse_ruby,
            "php": self._parse_php,
            "c": self._parse_c,
            "cpp": self._parse_cpp,
        }
        handler = dispatch.get(language)
        if handler is None:
            return ParsedFile(path=path, language=language)
        return handler(path, language, source, root)

    def _ensure_module(self, parsed: ParsedFile, path: str, source: bytes, root: Node, name: str) -> None:
        if not parsed.symbols:
            parsed.symbols.append(
                ParsedSymbol(
                    kind="module",
                    name=name,
                    qualified_name=name,
                    start_line=1,
                    end_line=max(1, root.end_point[0] + 1),
                    signature=f"module {name}",
                    docstring=None,
                    signature_hash=sha256_text(name),
                )
            )

    def _finalize_calls(self, parsed: ParsedFile, source: bytes, language: str) -> None:
        label_index = build_label_index([(s.qualified_name, s.name) for s in parsed.symbols])
        if language == "python":
            bodies = self._collect_py_bodies(source, parsed)
            parsed.calls.extend(extract_calls_python(source, bodies, label_index))
        elif language in {"javascript", "typescript"}:
            bodies = self._collect_js_bodies(source, parsed)
            parsed.calls.extend(extract_calls_js(source, bodies, label_index))
        elif language == "go":
            bodies = self._collect_go_bodies(source, parsed)
            parsed.calls.extend(extract_calls_go(source, bodies, label_index))
        elif language == "rust":
            bodies = self._collect_generic_bodies(source, parsed, "function_item")
            parsed.calls.extend(
                extract_calls_generic(
                    source,
                    bodies,
                    label_index,
                    call_types=frozenset({"call_expression"}),
                    skip_types=frozenset({"function_item"}),
                    callee_resolver=_callee_rust,
                )
            )
        elif language == "java":
            bodies = self._collect_generic_bodies(source, parsed, "method_declaration")
            parsed.calls.extend(
                extract_calls_generic(
                    source,
                    bodies,
                    label_index,
                    call_types=frozenset({"method_invocation"}),
                    skip_types=frozenset({"method_declaration", "constructor_declaration"}),
                    callee_resolver=_callee_java,
                )
            )

    def _collect_py_bodies(self, source: bytes, parsed: ParsedFile) -> list[tuple[str, Node]]:
        # Re-parse for bodies — stored during walk
        return getattr(parsed, "_py_bodies", [])

    def _collect_js_bodies(self, source: bytes, parsed: ParsedFile) -> list[tuple[str, Node]]:
        return getattr(parsed, "_js_bodies", [])

    def _collect_go_bodies(self, source: bytes, parsed: ParsedFile) -> list[tuple[str, Node]]:
        return getattr(parsed, "_go_bodies", [])

    def _collect_generic_bodies(self, source: bytes, parsed: ParsedFile, _kind: str) -> list[tuple[str, Node]]:
        return getattr(parsed, "_generic_bodies", [])

    def _parse_python(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []
        py_bodies: list[tuple[str, Node]] = []
        parsed._py_bodies = py_bodies  # type: ignore[attr-defined]

        def walk(node: Node) -> None:
            if node.type == "import_statement":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type == "import_from_statement":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type == "class_definition":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                _add_symbol(parsed, kind="class", name=class_name, qname=qname, node=node, source=source,
                            docstring=_docstring_from_body(source, node.child_by_field_name("body")))
                parent = ".".join(stack) if stack else module
                parsed.contains.append((parent if stack else module, qname))
                args = node.child_by_field_name("superclasses")
                if args:
                    for arg in args.children:
                        if arg.type == "identifier":
                            base = _node_text(source, arg)
                            parsed.inherits.append((qname, base))
                stack.append(class_name)
                for child in node.children:
                    walk(child)
                stack.pop()
                return
            elif node.type == "function_definition":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                func_name = _node_text(source, name_node)
                qname = ".".join(stack + [func_name]) if stack else func_name
                kind = "method" if stack else "function"
                _add_symbol(parsed, kind=kind, name=func_name, qname=qname, node=node, source=source,
                            docstring=_docstring_from_body(source, node.child_by_field_name("body")))
                parent = ".".join(stack) if stack else module
                parsed.contains.append((parent, qname))
                body = node.child_by_field_name("body")
                if body:
                    py_bodies.append((qname, body))
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        self._finalize_calls(parsed, source, language)
        return parsed

    def _parse_js(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []
        js_bodies: list[tuple[str, Node]] = []
        parsed._js_bodies = js_bodies  # type: ignore[attr-defined]

        def walk(node: Node) -> None:
            if node.type in {"import_statement", "import_declaration"}:
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type in {"class_declaration", "class"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                _add_symbol(parsed, kind="class", name=class_name, qname=qname, node=node, source=source)
                parsed.contains.append((module, qname))
                stack.append(class_name)
                for child in node.children:
                    walk(child)
                stack.pop()
                return
            elif node.type in {"function_declaration", "method_definition", "function"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                func_name = _node_text(source, name_node)
                qname = ".".join(stack + [func_name]) if stack else func_name
                kind = "method" if stack else "function"
                _add_symbol(parsed, kind=kind, name=func_name, qname=qname, node=node, source=source)
                parsed.contains.append((stack[-1] if stack else module, qname))
                body = node.child_by_field_name("body")
                if body:
                    js_bodies.append((qname, body))
                return
            elif node.type == "export_statement":
                for child in node.children:
                    walk(child)
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        self._finalize_calls(parsed, source, language)
        return parsed

    def _parse_go(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        parsed = ParsedFile(path=path, language=language)
        package_name = Path(path).stem
        go_bodies: list[tuple[str, Node]] = []
        parsed._go_bodies = go_bodies  # type: ignore[attr-defined]

        def walk(node: Node) -> None:
            nonlocal package_name
            if node.type == "package_clause":
                name = node.child_by_field_name("name")
                if name is not None:
                    package_name = _node_text(source, name)
            elif node.type == "import_declaration":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type == "function_declaration":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                func_name = _node_text(source, name_node)
                _add_symbol(parsed, kind="function", name=func_name, qname=func_name, node=node, source=source)
                parsed.contains.append((package_name, func_name))
                body = node.child_by_field_name("body")
                if body:
                    go_bodies.append((func_name, body))
                return
            elif node.type == "method_declaration":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                func_name = _node_text(source, name_node)
                _add_symbol(parsed, kind="method", name=func_name, qname=func_name, node=node, source=source)
                body = node.child_by_field_name("body")
                if body:
                    go_bodies.append((func_name, body))
                return
            elif node.type == "type_declaration":
                for child in node.children:
                    if child.type == "type_spec":
                        name_node = child.child_by_field_name("name")
                        if name_node:
                            type_name = _node_text(source, name_node)
                            _add_symbol(parsed, kind="class", name=type_name, qname=type_name, node=child, source=source)
                            parsed.contains.append((package_name, type_name))
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, package_name)
        self._finalize_calls(parsed, source, language)
        return parsed

    def _parse_rust(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        generic_bodies: list[tuple[str, Node]] = []
        parsed._generic_bodies = generic_bodies  # type: ignore[attr-defined]

        def walk(node: Node, impl_ctx: str | None = None) -> None:
            if node.type == "use_declaration":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type in {"struct_item", "enum_item", "trait_item"}:
                name_node = node.child_by_field_name("name")
                if name_node:
                    name = _node_text(source, name_node)
                    _add_symbol(parsed, kind="class", name=name, qname=name, node=node, source=source)
                    parsed.contains.append((module, name))
                return
            elif node.type == "function_item":
                name_node = node.child_by_field_name("name")
                if name_node:
                    name = _node_text(source, name_node)
                    qname = f"{impl_ctx}.{name}" if impl_ctx else name
                    _add_symbol(parsed, kind="method" if impl_ctx else "function", name=name, qname=qname, node=node, source=source)
                    body = node.child_by_field_name("body")
                    if body:
                        generic_bodies.append((qname, body))
                return
            elif node.type == "impl_item":
                type_node = node.child_by_field_name("type")
                ctx = _node_text(source, type_node).strip() if type_node else None
                body = node.child_by_field_name("body")
                if body:
                    for child in body.children:
                        walk(child, impl_ctx=ctx)
                return
            for child in node.children:
                walk(child, impl_ctx=impl_ctx)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        self._finalize_calls(parsed, source, language)
        return parsed

    def _parse_java(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []
        generic_bodies: list[tuple[str, Node]] = []
        parsed._generic_bodies = generic_bodies  # type: ignore[attr-defined]

        def walk(node: Node) -> None:
            if node.type == "import_declaration":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type in {"class_declaration", "interface_declaration"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                kind = "interface" if node.type == "interface_declaration" else "class"
                _add_symbol(parsed, kind=kind, name=class_name, qname=qname, node=node, source=source)
                parsed.contains.append((module, qname))
                stack.append(class_name)
                body = node.child_by_field_name("body")
                if body:
                    for child in body.children:
                        walk(child)
                stack.pop()
                return
            elif node.type in {"method_declaration", "constructor_declaration"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                method_name = _node_text(source, name_node)
                qname = ".".join(stack + [method_name]) if stack else method_name
                _add_symbol(parsed, kind="method", name=method_name, qname=qname, node=node, source=source)
                body = node.child_by_field_name("body")
                if body:
                    generic_bodies.append((qname, body))
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        self._finalize_calls(parsed, source, language)
        return parsed

    def _parse_ruby(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []

        def walk(node: Node) -> None:
            if node.type == "class":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    for child in node.children:
                        if child.type in {"constant", "scope_resolution"}:
                            name_node = child
                            break
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                _add_symbol(parsed, kind="class", name=class_name, qname=qname, node=node, source=source)
                stack.append(class_name)
                for child in node.children:
                    walk(child)
                stack.pop()
                return
            elif node.type in {"method", "singleton_method"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                method_name = _node_text(source, name_node)
                qname = ".".join(stack + [method_name]) if stack else method_name
                _add_symbol(parsed, kind="method", name=method_name, qname=qname, node=node, source=source)
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        return parsed

    def _parse_php(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []

        def walk(node: Node) -> None:
            if node.type == "namespace_use_declaration":
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type == "class_declaration":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                _add_symbol(parsed, kind="class", name=class_name, qname=qname, node=node, source=source)
                stack.append(class_name)
                for child in node.children:
                    walk(child)
                stack.pop()
                return
            elif node.type in {"function_definition", "method_declaration"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                func_name = _node_text(source, name_node)
                qname = ".".join(stack + [func_name]) if stack else func_name
                kind = "method" if stack else "function"
                _add_symbol(parsed, kind=kind, name=func_name, qname=qname, node=node, source=source)
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        return parsed

    def _parse_c(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        return self._parse_c_family(path, language, source, root)

    def _parse_cpp(self, path: str, language: str, source: bytes, root: Node) -> ParsedFile:
        return self._parse_c_family(path, language, source, root, with_classes=True)

    def _parse_c_family(
        self, path: str, language: str, source: bytes, root: Node, *, with_classes: bool = False
    ) -> ParsedFile:
        module = Path(path).stem
        parsed = ParsedFile(path=path, language=language)
        stack: list[str] = []

        def walk(node: Node) -> None:
            if node.type == "preproc_include":
                parsed.imports.append(_node_text(source, node).strip())
            elif with_classes and node.type == "class_specifier":
                name_node = node.child_by_field_name("name")
                if name_node:
                    class_name = _node_text(source, name_node)
                    _add_symbol(parsed, kind="class", name=class_name, qname=class_name, node=node, source=source)
                    stack.append(class_name)
                    for child in node.children:
                        walk(child)
                    stack.pop()
                return
            elif node.type == "function_definition":
                declarator = node.child_by_field_name("declarator")
                func_name = _declarator_name(source, declarator) if declarator else None
                if func_name:
                    qname = ".".join(stack + [func_name]) if stack else func_name
                    _add_symbol(parsed, kind="function", name=func_name, qname=qname, node=node, source=source)
                return
            for child in node.children:
                walk(child)

        walk(root)
        self._ensure_module(parsed, path, source, root, module)
        return parsed


def _declarator_name(source: bytes, node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "identifier":
        return _node_text(source, node)
    for child in node.children:
        result = _declarator_name(source, child)
        if result:
            return result
    return None


def _callee_rust(source: bytes, node: Node) -> str | None:
    fn = node.child_by_field_name("function")
    if fn is None:
        return None
    if fn.type == "identifier":
        return _node_text(source, fn)
    if fn.type == "field_expression":
        field = fn.child_by_field_name("field")
        if field:
            return _node_text(source, field)
    if fn.type == "scoped_identifier":
        name = fn.child_by_field_name("name")
        if name:
            return _node_text(source, name)
    return None


def _callee_java(source: bytes, node: Node) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node:
        return _node_text(source, name_node)
    return None


def parse_file(path: str, language: str, source_text: str) -> ParsedFile:
    return TreeSitterParser().parse_file(path, language, source_text)


def parsed_to_cache_dict(parsed: ParsedFile) -> dict[str, Any]:
    return {
        "imports": parsed.imports,
        "symbols": [
            {
                "kind": s.kind,
                "name": s.name,
                "qualified_name": s.qualified_name,
                "start_line": s.start_line,
                "end_line": s.end_line,
                "signature": s.signature,
                "docstring": s.docstring,
                "signature_hash": s.signature_hash,
            }
            for s in parsed.symbols
        ],
        "calls": parsed.calls,
        "contains": parsed.contains,
        "inherits": parsed.inherits,
    }


def parsed_from_cache_dict(path: str, language: str, data: dict[str, Any]) -> ParsedFile:
    parsed = ParsedFile(path=path, language=language, imports=data.get("imports", []))
    for s in data.get("symbols", []):
        parsed.symbols.append(ParsedSymbol(**s))
    parsed.calls = [tuple(c) for c in data.get("calls", [])]
    parsed.contains = [tuple(c) for c in data.get("contains", [])]
    parsed.inherits = [tuple(c) for c in data.get("inherits", [])]
    return parsed
