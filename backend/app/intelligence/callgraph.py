"""Second-pass call-graph extraction: resolve callee names to in-file symbols."""

from __future__ import annotations

from tree_sitter import Node


def _node_text(source: bytes, node: Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def build_label_index(symbols: list[tuple[str, str]]) -> dict[str, str]:
    """Map normalised label -> qualified_name. symbols: [(qualified_name, name), ...]."""
    index: dict[str, str] = {}
    for qname, name in symbols:
        index[name.lower()] = qname
        if "." in qname:
            index[qname.split(".")[-1].lower()] = qname
        index[qname.lower()] = qname
    return index


def extract_calls_python(
    source: bytes,
    function_bodies: list[tuple[str, Node]],
    label_index: dict[str, str],
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def walk_calls(node: Node, caller_qname: str) -> None:
        if node.type == "function_definition":
            return
        if node.type == "call":
            fn = node.child_by_field_name("function")
            if fn is not None:
                callee = _resolve_callee_python(source, fn)
                if callee:
                    tgt = label_index.get(callee.lower())
                    if tgt and tgt != caller_qname:
                        pair = (caller_qname, tgt)
                        if pair not in seen:
                            seen.add(pair)
                            calls.append(pair)
        for child in node.children:
            walk_calls(child, caller_qname)

    for caller_qname, body in function_bodies:
        walk_calls(body, caller_qname)
    return calls


def _resolve_callee_python(source: bytes, fn: Node) -> str | None:
    if fn.type == "identifier":
        return _node_text(source, fn)
    if fn.type == "attribute":
        attr = fn.child_by_field_name("attribute")
        if attr is not None:
            return _node_text(source, attr)
    return None


def extract_calls_js(
    source: bytes,
    function_bodies: list[tuple[str, Node]],
    label_index: dict[str, str],
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    skip_types = {"function_declaration", "arrow_function", "method_definition", "function"}

    def walk_calls(node: Node, caller_qname: str) -> None:
        if node.type in skip_types:
            return
        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            callee: str | None = None
            if fn is not None:
                if fn.type == "identifier":
                    callee = _node_text(source, fn)
                elif fn.type == "member_expression":
                    prop = fn.child_by_field_name("property")
                    if prop is not None:
                        callee = _node_text(source, prop)
            if callee:
                tgt = label_index.get(callee.lower())
                if tgt and tgt != caller_qname:
                    pair = (caller_qname, tgt)
                    if pair not in seen:
                        seen.add(pair)
                        calls.append(pair)
        for child in node.children:
            walk_calls(child, caller_qname)

    for caller_qname, body in function_bodies:
        walk_calls(body, caller_qname)
    return calls


def extract_calls_go(
    source: bytes,
    function_bodies: list[tuple[str, Node]],
    label_index: dict[str, str],
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def walk_calls(node: Node, caller_qname: str) -> None:
        if node.type in {"function_declaration", "method_declaration"}:
            return
        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            callee: str | None = None
            if fn is not None:
                if fn.type == "identifier":
                    callee = _node_text(source, fn)
                elif fn.type == "selector_expression":
                    field = fn.child_by_field_name("field")
                    if field is not None:
                        callee = _node_text(source, field)
            if callee:
                tgt = label_index.get(callee.lower())
                if tgt and tgt != caller_qname:
                    pair = (caller_qname, tgt)
                    if pair not in seen:
                        seen.add(pair)
                        calls.append(pair)
        for child in node.children:
            walk_calls(child, caller_qname)

    for caller_qname, body in function_bodies:
        walk_calls(body, caller_qname)
    return calls


def extract_calls_generic(
    source: bytes,
    function_bodies: list[tuple[str, Node]],
    label_index: dict[str, str],
    *,
    call_types: frozenset[str],
    skip_types: frozenset[str],
    callee_resolver,
) -> list[tuple[str, str]]:
    """Generic call-graph walk for Rust/Java/Ruby/PHP/C/C++."""
    calls: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def walk_calls(node: Node, caller_qname: str) -> None:
        if node.type in skip_types:
            return
        if node.type in call_types:
            callee = callee_resolver(source, node)
            if callee:
                tgt = label_index.get(callee.lower())
                if tgt and tgt != caller_qname:
                    pair = (caller_qname, tgt)
                    if pair not in seen:
                        seen.add(pair)
                        calls.append(pair)
        for child in node.children:
            walk_calls(child, caller_qname)

    for caller_qname, body in function_bodies:
        walk_calls(body, caller_qname)
    return calls
