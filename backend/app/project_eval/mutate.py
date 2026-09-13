"""AST mutation planning on indexed source. Execution happens on the agent."""

from __future__ import annotations

from dataclasses import dataclass

from tree_sitter import Node

from app.intelligence.parser import TreeSitterParser, _node_text
from app.project_eval.candidates import _walk

_parser = TreeSitterParser()

_ARID_TYPES = frozenset({"comment", "line_comment", "block_comment"})
_IMPORT_TYPES = frozenset(
    {"import_statement", "import_from_statement", "import_declaration"}
)

AOR = {
    "+": "-",
    "-": "+",
    "*": "/",
    "/": "*",
    "%": "*",
}
LCR = {
    "and": "or",
    "or": "and",
    "&&": "||",
    "||": "&&",
}
ROR = {
    "==": "!=",
    "!=": "==",
    "===": "!==",
    "!==": "===",
    "<": ">=",
    ">": "<=",
    "<=": ">",
    ">=": "<",
}


@dataclass(frozen=True)
class MutantSpec:
    mutant_id: str
    path: str
    start_byte: int
    end_byte: int
    replacement: str
    operator: str


def plan_mutants(
    path: str,
    language: str,
    source_text: str,
    *,
    changed_byte_ranges: list[tuple[int, int]] | None = None,
    max_mutants: int = 8,
) -> list[MutantSpec]:
    parsed, root, source = _parser.parse_with_tree(path, language, source_text)
    del parsed
    if root is None:
        return []
    specs: list[MutantSpec] = []

    def in_changed(node: Node) -> bool:
        if not changed_byte_ranges:
            return True
        for start, end in changed_byte_ranges:
            if node.end_byte > start and node.start_byte < end:
                return True
        return False

    for node in _walk(root):
        if node.type in _ARID_TYPES or node.type in _IMPORT_TYPES:
            continue
        if not in_changed(node):
            continue
        if len(specs) >= max_mutants:
            break
        if node.type == "binary_operator" or node.type == "&&" or node.type == "||":
            text = _node_text(source, node)
            if text in AOR:
                specs.append(
                    MutantSpec(
                        f"aor-{node.start_byte}",
                        path,
                        node.start_byte,
                        node.end_byte,
                        AOR[text],
                        "AOR",
                    )
                )
                continue
            if text in LCR:
                specs.append(
                    MutantSpec(
                        f"lcr-{node.start_byte}",
                        path,
                        node.start_byte,
                        node.end_byte,
                        LCR[text],
                        "LCR",
                    )
                )
                continue
            if text in ROR:
                specs.append(
                    MutantSpec(
                        f"ror-{node.start_byte}",
                        path,
                        node.start_byte,
                        node.end_byte,
                        ROR[text],
                        "ROR",
                    )
                )
                continue
        if node.type in {"binary_expression", "boolean_operator", "comparison_operator"}:
            op_node = None
            for child in node.children:
                tok = _node_text(source, child)
                if tok in AOR or tok in LCR or tok in ROR:
                    op_node = child
                    break
            if op_node is None:
                continue
            tok = _node_text(source, op_node)
            table = AOR if tok in AOR else LCR if tok in LCR else ROR
            specs.append(
                MutantSpec(
                    f"{table is AOR and 'aor' or table is LCR and 'lcr' or 'ror'}-{op_node.start_byte}",
                    path,
                    op_node.start_byte,
                    op_node.end_byte,
                    table[tok],
                    "AOR" if tok in AOR else "LCR" if tok in LCR else "ROR",
                )
            )
            continue
        if node.type in {"unary_operator", "not_operator", "unary_expression"}:
            tok = _node_text(source, node)
            if tok.startswith("!") or tok.startswith("not ") or tok.startswith("-"):
                inner = node.children[-1] if node.children else None
                if inner is not None:
                    specs.append(
                        MutantSpec(
                            f"uoi-{node.start_byte}",
                            path,
                            node.start_byte,
                            node.end_byte,
                            _node_text(source, inner),
                            "UOI",
                        )
                    )
            continue
        if node.type in {"return_statement", "expression_statement"} and node.parent is not None:
            specs.append(
                MutantSpec(
                    f"sbr-{node.start_byte}",
                    path,
                    node.start_byte,
                    node.end_byte,
                    "",
                    "SBR",
                )
            )
    # one mutant per changed node: already skipped after first op
    unique: dict[int, MutantSpec] = {}
    for spec in specs:
        unique.setdefault(spec.start_byte, spec)
    return list(unique.values())[:max_mutants]
