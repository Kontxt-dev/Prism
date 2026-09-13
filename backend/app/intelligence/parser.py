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
    body_snippet: str | None = None
    receiver: str | None = None
    scope: str | None = None


@dataclass
class ParsedFile:
    path: str
    language: str
    imports: list[str] = field(default_factory=list)
    symbols: list[ParsedSymbol] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    contains: list[tuple[str, str]] = field(default_factory=list)
    inherits: list[tuple[str, str]] = field(default_factory=list)
    implements: list[tuple[str, str]] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)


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


def _body_snippet(source: bytes, node: Node, max_len: int = 500) -> str | None:
    body = node.child_by_field_name("body")
    text = _node_text(source, body if body is not None else node)
    collapsed = " ".join(text.split())
    if not collapsed:
        return None
    if len(collapsed) > max_len:
        return collapsed[: max_len - 3] + "..."
    return collapsed


_CALLABLE_VALUE_TYPES = frozenset(
    {
        "arrow_function",
        "function",
        "function_expression",
        "function_definition",
        "lambda",
        "func_literal",
    }
)

_CONSTANT_VALUE_TYPES = frozenset(
    {
        "dictionary",
        "dict",
        "list",
        "tuple",
        "set",
        "string",
        "integer",
        "float",
        "true",
        "false",
        "none",
        "null",
        "true",
        "false",
        "object",
        "array",
        "template_string",
        "number",
        "binary_expression",
        "unary_expression",
        "call_expression",  # e.g. frozenset({...}) — still useful as named constant
        "parenthesized_expression",
        "identifier",
        "attribute",
        "subscript",
        "conditional_expression",
        "as_expression",
        "type_assertion",
        "new_expression",
        "await_expression",
    }
)


def _looks_like_constant_name(name: str) -> bool:
    if not name or not name[0].isalpha() and name[0] != "_":
        return False
    # ALL_CAPS, or camelCase config-like names ending with Map/Config/etc.
    letters = [c for c in name if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and any(c.isupper() for c in name):
        return True
    lower = name.lower()
    return any(
        lower.endswith(suffix)
        for suffix in (
            "map",
            "maps",
            "config",
            "configs",
            "settings",
            "options",
            "defaults",
            "constants",
            "scopes",
            "permissions",
            "roles",
            "routes",
            "table",
            "schema",
            "enum",
            "flags",
        )
    )


def _is_constant_value(value_node: Node | None) -> bool:
    if value_node is None:
        return False
    if value_node.type in _CALLABLE_VALUE_TYPES:
        return False
    if value_node.type in _CONSTANT_VALUE_TYPES:
        return True
    # Nested: assignment of a dict/list wrapped in parentheses etc.
    if value_node.child_count > 0:
        for child in value_node.children:
            if child.type in _CALLABLE_VALUE_TYPES:
                return False
            if child.type in {"dictionary", "list", "object", "array", "tuple", "set"}:
                return True
    return False


def _add_constant_symbol(
    parsed: ParsedFile,
    *,
    name: str,
    qname: str,
    node: Node,
    source: bytes,
    exported: bool = False,
    scope: str | None = None,
) -> ParsedSymbol | None:
    if not name or name.startswith("__"):
        return None
    # Avoid duplicates with already-registered callables/classes of same qname.
    if any(s.qualified_name == qname for s in parsed.symbols):
        return None
    sym = _add_symbol(
        parsed,
        kind="constant",
        name=name,
        qname=qname,
        node=node,
        source=source,
        scope=scope,
    )
    if exported:
        parsed.exports.append(qname)
    return sym


def _python_assignment_targets(node: Node, source: bytes) -> list[tuple[str, Node]]:
    """Return (name, assignment_node) for simple module-level targets."""
    targets: list[tuple[str, Node]] = []
    left = node.child_by_field_name("left")
    if left is None:
        # expression_statement wrapping assignment
        for child in node.children:
            if child.type in {"assignment", "augmented_assignment"}:
                return _python_assignment_targets(child, source)
        return targets
    if left.type == "identifier":
        targets.append((_node_text(source, left), node))
    elif left.type == "pattern_list":
        for child in left.children:
            if child.type == "identifier":
                targets.append((_node_text(source, child), node))
    return targets


def _js_const_kind(node: Node) -> str | None:
    """Return 'const'/'let'/'var' keyword for a lexical/variable declaration."""
    for child in node.children:
        if child.type in {"const", "let", "var"}:
            return child.type
        text = child.type
        if text in {"const", "let", "var"}:
            return text
    # Keyword tokens may appear as anonymous nodes
    for child in node.children:
        try:
            t = child.text.decode("utf-8", errors="replace") if child.text else ""
        except Exception:
            t = ""
        if t in {"const", "let", "var"}:
            return t
    return None


def _add_symbol(
    parsed: ParsedFile,
    *,
    kind: str,
    name: str,
    qname: str,
    node: Node,
    source: bytes,
    docstring: str | None = None,
    receiver: str | None = None,
    scope: str | None = None,
) -> ParsedSymbol:
    signature = _first_line_signature(source, node)
    scope_value = scope
    if scope_value is None and "." in qname:
        scope_value = qname.rsplit(".", 1)[0]
    elif scope_value is None and receiver:
        scope_value = receiver
    sym = ParsedSymbol(
        kind=kind,
        name=name,
        qualified_name=qname,
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        signature=signature,
        docstring=docstring,
        signature_hash=sha256_text(signature),
        body_snippet=_body_snippet(source, node, max_len=2000),
        receiver=receiver,
        scope=scope_value,
    )
    parsed.symbols.append(sym)
    return sym


def _go_receiver_type(source: bytes, receiver_node: Node | None) -> str | None:
    if receiver_node is None:
        return None

    def walk(node: Node) -> str | None:
        if node.type in {"type_identifier", "identifier"} and node.parent and node.parent.type in {
            "pointer_type",
            "parameter_declaration",
            "parameter_list",
            "receiver",
        }:
            # Prefer type_identifier under pointer/value receiver
            if node.type == "type_identifier":
                return _node_text(source, node)
        if node.type == "type_identifier":
            return _node_text(source, node)
        for child in node.children:
            found = walk(child)
            if found:
                return found
        return None

    return walk(receiver_node)


def _is_protocol_like(name: str) -> bool:
    return bool(name) and (
        name.endswith("Protocol")
        or name.endswith("Interface")
        or name in {"ABC", "Protocol"}
        or name.startswith("I") and len(name) > 1 and name[1].isupper()
    )


class TreeSitterParser:
    def __init__(self) -> None:
        self._parsers: dict[str, Parser] = {}
        self._languages: dict[str, Language] = {
            "python": Language(ts_py.language()),
            "javascript": Language(ts_js.language()),
            "jsx": Language(getattr(ts_js, "language_jsx", ts_js.language)()),
            "typescript": Language(ts_ts.language_typescript()),
            "tsx": Language(ts_ts.language_tsx()),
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

    def _grammar_key(self, language: str, path: str) -> str:
        ext = Path(path).suffix.lower()
        if ext == ".tsx":
            return "tsx"
        if ext == ".jsx":
            return "jsx"
        return language

    def _get_parser(self, language: str, path: str) -> Parser | None:
        key = self._grammar_key(language, path)
        if key not in self._languages:
            return None
        if key not in self._parsers:
            self._parsers[key] = Parser(self._languages[key])
        return self._parsers[key]

    def parse_with_tree(
        self, path: str, language: str, source_text: str
    ) -> tuple[ParsedFile, Node | None, bytes]:
        """Parse file and keep the tree root for extra structural walks."""
        parser = self._get_parser(language, path)
        source = source_text.encode("utf-8")
        if parser is None:
            return ParsedFile(path=path, language=language), None, source

        tree = parser.parse(source)
        root = tree.root_node
        parsed = self._dispatch_parse(path, language, source, root)
        return parsed, root, source

    def parse_file(self, path: str, language: str, source_text: str) -> ParsedFile:
        parsed, _, _ = self.parse_with_tree(path, language, source_text)
        return parsed

    def _dispatch_parse(
        self, path: str, language: str, source: bytes, root: Node
    ) -> ParsedFile:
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
                bases: list[str] = []
                args = node.child_by_field_name("superclasses")
                if args:
                    for arg in args.children:
                        if arg.type == "identifier":
                            bases.append(_node_text(source, arg))
                        elif arg.type == "attribute":
                            bases.append(_node_text(source, arg).split(".")[-1])
                is_interface = any(_is_protocol_like(base) for base in bases) or class_name.endswith(
                    "Protocol"
                )
                kind = "interface" if is_interface else "class"
                if is_interface:
                    interface_names.add(class_name)
                    interface_names.add(qname)
                _add_symbol(
                    parsed,
                    kind=kind,
                    name=class_name,
                    qname=qname,
                    node=node,
                    source=source,
                    docstring=_docstring_from_body(source, node.child_by_field_name("body")),
                )
                parent = ".".join(stack) if stack else module
                parsed.contains.append((parent if stack else module, qname))
                for base in bases:
                    if _is_protocol_like(base) or base in interface_names:
                        parsed.implements.append((qname, base))
                    else:
                        parsed.inherits.append((qname, base))
                stack.append(class_name)
                for child in node.children:
                    walk(child)
                stack.pop()
                return
            elif node.type == "function_definition":
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    for child in node.children:
                        walk(child)
                    return
                func_name = _node_text(source, name_node)
                qname = ".".join(stack + [func_name]) if stack else func_name
                kind = "method" if stack else "function"
                receiver = stack[-1] if stack else None
                _add_symbol(
                    parsed,
                    kind=kind,
                    name=func_name,
                    qname=qname,
                    node=node,
                    source=source,
                    docstring=_docstring_from_body(source, node.child_by_field_name("body")),
                    receiver=receiver,
                    scope=".".join(stack) if stack else None,
                )
                parent = ".".join(stack) if stack else module
                parsed.contains.append((parent, qname))
                body = node.child_by_field_name("body")
                if body:
                    py_bodies.append((qname, body))
                for child in node.children:
                    walk(child)
                return
            elif node.type in {"assignment", "augmented_assignment"} and not stack:
                # Module-level constants / config maps (e.g. ACTION_SCOPE_MAP).
                right = node.child_by_field_name("right")
                if _is_constant_value(right):
                    for name, assign_node in _python_assignment_targets(node, source):
                        if _looks_like_constant_name(name) or (
                            right is not None
                            and right.type in {"dictionary", "list", "tuple", "set"}
                        ):
                            qname = name
                            sym = _add_constant_symbol(
                                parsed,
                                name=name,
                                qname=qname,
                                node=assign_node,
                                source=source,
                                scope=module,
                            )
                            if sym is not None:
                                parsed.contains.append((module, qname))
                return
            elif node.type == "expression_statement" and not stack:
                for child in node.children:
                    if child.type in {"assignment", "augmented_assignment"}:
                        walk(child)
                return
            elif node.type == "type_alias_statement" and not stack:
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = _node_text(source, name_node)
                    _add_constant_symbol(
                        parsed,
                        name=name,
                        qname=name,
                        node=node,
                        source=source,
                        scope=module,
                    )
                return
            for child in node.children:
                walk(child)

        interface_names: set[str] = set()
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

        def _register_js_function(node: Node, func_name: str, *, exported: bool = False) -> None:
            qname = ".".join(stack + [func_name]) if stack else func_name
            kind = "method" if stack else "function"
            _add_symbol(
                parsed,
                kind=kind,
                name=func_name,
                qname=qname,
                node=node,
                source=source,
                receiver=stack[-1] if stack else None,
                scope=".".join(stack) if stack else None,
            )
            parsed.contains.append((stack[-1] if stack else module, qname))
            if exported:
                parsed.exports.append(qname)
            body = node.child_by_field_name("body")
            if body:
                js_bodies.append((qname, body))

        def walk(node: Node, *, in_export: bool = False) -> None:
            if node.type in {"import_statement", "import_declaration"}:
                parsed.imports.append(_node_text(source, node).strip())
            elif node.type in {"class_declaration", "class", "interface_declaration"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    return
                class_name = _node_text(source, name_node)
                qname = ".".join(stack + [class_name])
                kind = "interface" if node.type == "interface_declaration" else "class"
                _add_symbol(parsed, kind=kind, name=class_name, qname=qname, node=node, source=source)
                parsed.contains.append((module, qname))
                if in_export:
                    parsed.exports.append(qname)
                # heritage: extends / implements
                for child in node.children:
                    if child.type in {"class_heritage", "extends_clause"}:
                        for part in child.children:
                            if part.type in {"identifier", "type_identifier", "member_expression"}:
                                parsed.inherits.append((qname, _node_text(source, part).split(".")[-1]))
                    elif child.type == "implements_clause":
                        for part in child.children:
                            if part.type in {"type_identifier", "identifier"}:
                                parsed.implements.append((qname, _node_text(source, part)))
                stack.append(class_name)
                for child in node.children:
                    walk(child, in_export=False)
                stack.pop()
                return
            elif node.type in {"function_declaration", "method_definition", "function"}:
                name_node = node.child_by_field_name("name")
                if name_node is None:
                    for child in node.children:
                        walk(child, in_export=in_export)
                    return
                func_name = _node_text(source, name_node)
                _register_js_function(node, func_name, exported=in_export)
                return
            elif node.type == "lexical_declaration":
                kind_kw = _js_const_kind(node)
                for child in node.children:
                    if child.type != "variable_declarator":
                        continue
                    name_node = child.child_by_field_name("name")
                    value_node = child.child_by_field_name("value")
                    if name_node is None or value_node is None:
                        continue
                    if value_node.type in {"arrow_function", "function", "function_expression"}:
                        _register_js_function(
                            value_node, _node_text(source, name_node), exported=in_export
                        )
                        continue
                    # Module-level const maps / configs (ACTION_SCOPE_MAP, etc.).
                    if not stack and kind_kw == "const" and (
                        _is_constant_value(value_node)
                        or _looks_like_constant_name(_node_text(source, name_node))
                    ):
                        name = _node_text(source, name_node)
                        qname = name
                        sym = _add_constant_symbol(
                            parsed,
                            name=name,
                            qname=qname,
                            node=child,
                            source=source,
                            exported=in_export,
                            scope=module,
                        )
                        if sym is not None:
                            parsed.contains.append((module, qname))
                return
            elif node.type == "variable_declarator":
                name_node = node.child_by_field_name("name")
                value_node = node.child_by_field_name("value")
                if name_node is not None and value_node is not None:
                    if value_node.type in {"arrow_function", "function", "function_expression"}:
                        _register_js_function(
                            value_node, _node_text(source, name_node), exported=in_export
                        )
                return
            elif node.type == "enum_declaration" and not stack:
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = _node_text(source, name_node)
                    _add_constant_symbol(
                        parsed,
                        name=name,
                        qname=name,
                        node=node,
                        source=source,
                        exported=in_export,
                        scope=module,
                    )
                return
            elif node.type == "export_statement":
                for child in node.children:
                    if child.type == "export_clause":
                        for part in child.children:
                            if part.type == "export_specifier":
                                name_node = part.child_by_field_name("name") or part.child_by_field_name("alias")
                                if name_node is not None:
                                    parsed.exports.append(_node_text(source, name_node))
                    else:
                        walk(child, in_export=True)
                return
            for child in node.children:
                walk(child, in_export=in_export)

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
                receiver = _go_receiver_type(source, node.child_by_field_name("receiver"))
                qname = f"{receiver}.{func_name}" if receiver else func_name
                _add_symbol(
                    parsed,
                    kind="method",
                    name=func_name,
                    qname=qname,
                    node=node,
                    source=source,
                    receiver=receiver,
                    scope=receiver,
                )
                if receiver:
                    parsed.contains.append((receiver, qname))
                else:
                    parsed.contains.append((package_name, qname))
                body = node.child_by_field_name("body")
                if body:
                    go_bodies.append((qname, body))
                return
            elif node.type == "type_declaration":
                for child in node.children:
                    if child.type == "type_spec":
                        name_node = child.child_by_field_name("name")
                        if name_node:
                            type_name = _node_text(source, name_node)
                            type_node = child.child_by_field_name("type")
                            kind = "interface" if type_node and type_node.type == "interface_type" else "class"
                            _add_symbol(
                                parsed,
                                kind=kind,
                                name=type_name,
                                qname=type_name,
                                node=child,
                                source=source,
                            )
                            parsed.contains.append((package_name, type_name))
                return
            elif node.type == "const_declaration":
                for child in node.children:
                    if child.type != "const_spec":
                        continue
                    name_node = child.child_by_field_name("name")
                    if name_node is None:
                        # Multiple names under const_spec
                        for part in child.children:
                            if part.type == "identifier":
                                name = _node_text(source, part)
                                _add_constant_symbol(
                                    parsed,
                                    name=name,
                                    qname=name,
                                    node=child,
                                    source=source,
                                    scope=package_name,
                                )
                                parsed.contains.append((package_name, name))
                        continue
                    name = _node_text(source, name_node)
                    _add_constant_symbol(
                        parsed,
                        name=name,
                        qname=name,
                        node=child,
                        source=source,
                        scope=package_name,
                    )
                    parsed.contains.append((package_name, name))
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
            elif node.type in {"const_item", "static_item"} and impl_ctx is None:
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = _node_text(source, name_node)
                    _add_constant_symbol(
                        parsed,
                        name=name,
                        qname=name,
                        node=node,
                        source=source,
                        scope=module,
                    )
                    parsed.contains.append((module, name))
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
                for child in node.children:
                    if child.type == "superclass":
                        for part in child.children:
                            if part.type == "type_identifier":
                                parsed.inherits.append((qname, _node_text(source, part)))
                    elif child.type == "super_interfaces":
                        for part in child.children:
                            if part.type == "type_identifier":
                                parsed.implements.append((qname, _node_text(source, part)))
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
                receiver = stack[-1] if stack else None
                _add_symbol(
                    parsed,
                    kind="method",
                    name=method_name,
                    qname=qname,
                    node=node,
                    source=source,
                    receiver=receiver,
                    scope=".".join(stack) if stack else None,
                )
                body = node.child_by_field_name("body")
                if body:
                    generic_bodies.append((qname, body))
                return
            elif node.type == "field_declaration":
                # static final / public static constants
                modifiers = " ".join(
                    _node_text(source, c)
                    for c in node.children
                    if c.type == "modifiers"
                ).lower()
                if "static" in modifiers or "final" in modifiers:
                    for child in node.children:
                        if child.type == "variable_declarator":
                            name_node = child.child_by_field_name("name")
                            if name_node is None:
                                continue
                            name = _node_text(source, name_node)
                            qname = ".".join(stack + [name]) if stack else name
                            _add_constant_symbol(
                                parsed,
                                name=name,
                                qname=qname,
                                node=child,
                                source=source,
                                scope=".".join(stack) if stack else module,
                            )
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
                "body_snippet": s.body_snippet,
                "signature_hash": s.signature_hash,
                "receiver": s.receiver,
                "scope": s.scope,
            }
            for s in parsed.symbols
        ],
        "calls": parsed.calls,
        "contains": parsed.contains,
        "inherits": parsed.inherits,
        "implements": parsed.implements,
        "exports": parsed.exports,
    }


def parsed_from_cache_dict(path: str, language: str, data: dict[str, Any]) -> ParsedFile:
    parsed = ParsedFile(path=path, language=language, imports=data.get("imports", []))
    for s in data.get("symbols", []):
        known = {
            "kind",
            "name",
            "qualified_name",
            "start_line",
            "end_line",
            "signature",
            "docstring",
            "signature_hash",
            "body_snippet",
            "receiver",
            "scope",
        }
        payload = {k: s.get(k) for k in known if k in s or k in {
            "kind", "name", "qualified_name", "start_line", "end_line", "signature",
            "docstring", "signature_hash",
        }}
        parsed.symbols.append(ParsedSymbol(**payload))
    parsed.calls = [tuple(c) for c in data.get("calls", [])]
    parsed.contains = [tuple(c) for c in data.get("contains", [])]
    parsed.inherits = [tuple(c) for c in data.get("inherits", [])]
    parsed.implements = [tuple(c) for c in data.get("implements", [])]
    parsed.exports = list(data.get("exports", []))
    return parsed
