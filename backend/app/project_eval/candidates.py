"""AST candidate extraction. Tree-sitter node types only — no regex packs."""

from __future__ import annotations

from urllib.parse import urlparse

from tree_sitter import Node

from app.intelligence.language_capabilities import (
    DOCUMENT_LANGUAGES,
    STRUCTURAL_CORE,
    STRUCTURAL_OPTIONAL,
    capability_for_language,
)
from app.intelligence.parser import TreeSitterParser, _node_text
from app.intelligence.scanner import detect_language
from app.project_eval.paths import posix_path
from app.project_eval.schemas import Candidate

_HANDLER_TYPES = frozenset(
    {
        "try_statement",
        "except_clause",
        "except_group_clause",
        "catch_clause",
        "finally_clause",
    }
)
_FUNC_TYPES = frozenset(
    {
        "function_definition",
        "function_declaration",
        "function_item",
        "method_definition",
        "method_declaration",
        "func_declaration",
        "arrow_function",
        "function_expression",
        "function",
        "method",
    }
)
_IMPORT_TYPES = frozenset(
    {
        "import_statement",
        "import_from_statement",
        "import_declaration",
        "import_spec",
    }
)
_COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})
_SCHEMA_TYPES = frozenset(
    {
        "class_definition",
        "class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "type_definition",
        "struct_item",
        "enum_item",
    }
)

_parser = TreeSitterParser()


def _walk(node: Node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _line(node: Node) -> tuple[int, int]:
    return node.start_point[0] + 1, node.end_point[0] + 1


def _cand(
    *,
    kind: str,
    path: str,
    node: Node | None,
    start_line: int,
    end_line: int,
    symbol_qname: str | None = None,
    node_type: str | None = None,
    extra: dict | None = None,
    language: str | None = None,
    start_byte: int | None = None,
    end_byte: int | None = None,
) -> Candidate:
    return Candidate(
        kind=kind,
        path=posix_path(path),
        start_line=start_line,
        end_line=end_line,
        symbol_qname=symbol_qname,
        node_type=node_type or (node.type if node is not None else None),
        extra=extra or {},
        start_byte=start_byte if start_byte is not None else (node.start_byte if node is not None else None),
        end_byte=end_byte if end_byte is not None else (node.end_byte if node is not None else None),
        language=language,
    )


def _is_string_node(node: Node) -> bool:
    return node.type in {
        "string",
        "string_literal",
        "interpreted_string_literal",
        "raw_string_literal",
        "template_string",
        "string_content",
    }


def _literal_string(source: bytes, node: Node) -> str | None:
    if not _is_string_node(node) and node.type not in {"expression", "argument", "arguments"}:
        if node.child_count and _is_string_node(node.children[0]):
            return _literal_string(source, node.children[0])
        return None
    text = _node_text(source, node).strip()
    if len(text) >= 2 and text[0] in "'\"`" and text[-1] == text[0]:
        text = text[1:-1]
    return text


def parse_listen_target(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    if "://" in text:
        parsed = urlparse(text)
        if parsed.scheme and (parsed.hostname or parsed.netloc):
            return text
        return None
    if ":" in text:
        host, _, port = text.rpartition(":")
        host = host.strip("[]")
        if host and port.isdigit():
            return text
    return None


def _binary_compares_nil(source: bytes, node: Node) -> bool:
    if node is None:
        return False
    if node.type in {"parenthesized_expression", "unary_expression"}:
        inner = node.child_by_field_name("operand") or node.child_by_field_name("argument")
        if inner is None and node.child_count:
            named = [c for c in node.children if c.is_named]
            inner = named[0] if named else node.children[0]
        return _binary_compares_nil(source, inner) if inner is not None else False
    if node.type != "binary_expression":
        for child in node.children:
            if child.is_named and _binary_compares_nil(source, child):
                return True
        return False
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if left is None or right is None:
        return False
    for side in (left, right):
        if side.type == "nil" or _node_text(source, side) == "nil":
            return True
    return False


def _empty_body(node: Node) -> bool:
    body = node.child_by_field_name("body")
    if body is None:
        # arrow with expression body is not empty
        return False
    if body.type in {"pass_statement"}:
        return True
    named = [c for c in body.children if c.is_named]
    if not named:
        return True
    if len(named) == 1 and named[0].type in {"pass_statement", "ellipsis"}:
        return True
    return False


def _enclosing_symbol(parsed_symbols, line: int) -> str | None:
    best = None
    best_span = 10**9
    for sym in parsed_symbols:
        if sym.start_line <= line <= sym.end_line:
            span = sym.end_line - sym.start_line
            if span < best_span:
                best_span = span
                best = sym.qualified_name
    return best


def extract_candidates(
    path: str,
    source_text: str,
    *,
    language: str | None = None,
    changed: bool = False,
    hunks: list[tuple[int, int]] | None = None,
    collected_test_paths: set[str] | None = None,
) -> list[Candidate]:
    """Walk one file. `changed` forces changed_symbol/diff_hunk even with no handlers."""
    rel = posix_path(path)
    lang = language or detect_language(rel) or ""
    cap = capability_for_language(lang)
    out: list[Candidate] = []

    if cap.tier in {"document", "detected", "unsupported"} or lang in DOCUMENT_LANGUAGES:
        if changed:
            out.append(
                _cand(
                    kind="unparsed_file" if not cap.parser_available else "changed_symbol",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=max(1, source_text.count("\n") + 1),
                    language=lang or None,
                    extra={"tier": cap.tier},
                )
            )
        return out

    if lang not in STRUCTURAL_CORE | STRUCTURAL_OPTIONAL or not cap.parser_available:
        if changed:
            out.append(
                _cand(
                    kind="unparsed_file",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=max(1, source_text.count("\n") + 1),
                    language=lang or None,
                    extra={"tier": cap.tier},
                )
            )
        return out

    parsed, root, source = _parser.parse_with_tree(rel, lang, source_text)
    if root is None:
        if changed:
            out.append(
                _cand(
                    kind="unparsed_file",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=max(1, source_text.count("\n") + 1),
                    language=lang,
                )
            )
        return out

    if changed:
        for sym in parsed.symbols:
            if sym.kind in {"module"}:
                continue
            out.append(
                _cand(
                    kind="changed_symbol",
                    path=rel,
                    node=None,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    symbol_qname=sym.qualified_name,
                    node_type=sym.kind,
                    language=lang,
                )
            )
        if not any(c.kind == "changed_symbol" for c in out):
            out.append(
                _cand(
                    kind="changed_symbol",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=max(1, source_text.count("\n") + 1),
                    language=lang,
                    extra={"whole_file": True},
                )
            )
        for start, end in hunks or []:
            out.append(
                _cand(
                    kind="diff_hunk",
                    path=rel,
                    node=None,
                    start_line=start,
                    end_line=end,
                    language=lang,
                )
            )

    test_member = bool(collected_test_paths and rel in collected_test_paths)
    has_testing_abi = lang == "go" and any("testing" in (imp or "") for imp in parsed.imports)

    for node in _walk(root):
        if node.type in _COMMENT_TYPES or node.type in _IMPORT_TYPES:
            continue
        start, end = _line(node)
        qname = _enclosing_symbol(parsed.symbols, start)

        if node.type in _HANDLER_TYPES:
            out.append(
                _cand(
                    kind="error_handler",
                    path=rel,
                    node=node,
                    start_line=start,
                    end_line=end,
                    symbol_qname=qname,
                    language=lang,
                )
            )

        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            if fn is not None and fn.type in {"member_expression", "selector_expression"}:
                prop = fn.child_by_field_name("property") or fn.child_by_field_name("field")
                if prop is not None and _node_text(source, prop) == "catch":
                    out.append(
                        _cand(
                            kind="error_handler",
                            path=rel,
                            node=node,
                            start_line=start,
                            end_line=end,
                            symbol_qname=qname,
                            node_type="catch_call",
                            language=lang,
                        )
                    )

        if node.type == "if_statement" and lang == "go":
            cond = node.child_by_field_name("condition")
            if cond is not None and _binary_compares_nil(source, cond):
                out.append(
                    _cand(
                        kind="error_handler",
                        path=rel,
                        node=node,
                        start_line=start,
                        end_line=end,
                        symbol_qname=qname,
                        node_type="nil_compare",
                        language=lang,
                    )
                )

        if node.type in _FUNC_TYPES and _empty_body(node):
            out.append(
                _cand(
                    kind="empty_body",
                    path=rel,
                    node=node,
                    start_line=start,
                    end_line=end,
                    symbol_qname=qname,
                    language=lang,
                )
            )

        if node.type == "assert_statement":
            out.append(
                _cand(
                    kind="test_unit",
                    path=rel,
                    node=node,
                    start_line=start,
                    end_line=end,
                    symbol_qname=qname,
                    extra={"has_assert": True},
                    language=lang,
                )
            )

        if node.type in _SCHEMA_TYPES:
            out.append(
                _cand(
                    kind="schema_symbol",
                    path=rel,
                    node=node,
                    start_line=start,
                    end_line=end,
                    symbol_qname=qname,
                    language=lang,
                )
            )

        # Decorated functions are HTTP/CLI entry candidates (grammar), not a framework list.
        if node.type in {"decorated_definition", "decorator"}:
            target = node.child_by_field_name("definition") or node.parent
            t_start, t_end = _line(target) if target is not None else (start, end)
            out.append(
                _cand(
                    kind="http_entrypoint",
                    path=rel,
                    node=target or node,
                    start_line=t_start,
                    end_line=t_end,
                    symbol_qname=qname,
                    language=lang,
                )
            )

        if node.type == "call_expression":
            args = node.child_by_field_name("arguments")
            scan_nodes = list(args.children) if args is not None else list(node.children)
            for child in scan_nodes:
                literal = _literal_string(source, child)
                if not literal:
                    continue
                target = parse_listen_target(literal)
                if target:
                    out.append(
                        _cand(
                            kind="http_entrypoint",
                            path=rel,
                            node=node,
                            start_line=start,
                            end_line=end,
                            symbol_qname=qname,
                            extra={"listen": target},
                            language=lang,
                        )
                    )

    for sym in parsed.symbols:
        if sym.name == "main" and sym.kind in {"function", "method", "module"}:
            out.append(
                _cand(
                    kind="cli_entrypoint",
                    path=rel,
                    node=None,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    symbol_qname=sym.qualified_name,
                    language=lang,
                )
            )

    if changed:
        for imp in parsed.imports:
            out.append(
                _cand(
                    kind="prod_import",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=1,
                    extra={"import": imp},
                    language=lang,
                )
            )
        for caller, callee in parsed.calls:
            out.append(
                _cand(
                    kind="call_graph_slice",
                    path=rel,
                    node=None,
                    start_line=1,
                    end_line=1,
                    symbol_qname=caller,
                    extra={"callee": callee},
                    language=lang,
                )
            )

    if test_member or has_testing_abi:
        for sym in parsed.symbols:
            if sym.kind not in {"function", "method"}:
                continue
            if has_testing_abi and not (sym.name.startswith("Test") and len(sym.name) > 4):
                if not test_member:
                    continue
            out.append(
                _cand(
                    kind="test_unit",
                    path=rel,
                    node=None,
                    start_line=sym.start_line,
                    end_line=sym.end_line,
                    symbol_qname=sym.qualified_name,
                    language=lang,
                    extra={"testing_abi": has_testing_abi and sym.name.startswith("Test")},
                )
            )
        # Top-level call expressions in collected test files (covers `it(...)` callbacks
        # without naming assertion APIs).
        if test_member and root is not None:
            for node in root.children:
                if node.type == "expression_statement" and node.child_count:
                    inner = node.children[0]
                    if inner.type == "call_expression":
                        start, end = _line(inner)
                        out.append(
                            _cand(
                                kind="test_unit",
                                path=rel,
                                node=inner,
                                start_line=start,
                                end_line=end,
                                language=lang,
                                extra={"call": True},
                            )
                        )

    return out


def extract_stack_frame_candidates(
    indexed_paths: list[str], stdout: str, *, kind: str = "stack_frame"
) -> list[Candidate]:
    from app.project_eval.verify import indexed_path_in_output

    out: list[Candidate] = []
    for path, line in indexed_path_in_output(indexed_paths, stdout):
        loc = line or 1
        out.append(
            Candidate(
                kind=kind,
                path=path,
                start_line=loc,
                end_line=loc,
                extra={"from_stdout": True},
            )
        )
    return out
