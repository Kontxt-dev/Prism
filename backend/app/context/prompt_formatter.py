"""Shared Prism context prompt formatter.

Ports the browser extension `formatContextBlock()` logic so every surface
(extensions, GPT Actions, MCP, agent bridge) emits the same prompt text.
"""

from __future__ import annotations

from typing import Any

_DEFAULT_INSTRUCTIONS = (
    "Answer ONLY using the Prism evidence below. Cite file paths and line ranges. "
    "If evidence is thin, say so — do not invent modules."
)


def format_context_block(
    *,
    project_name: str | None = None,
    symbols: list[dict[str, Any]] | None = None,
    memories: list[dict[str, Any]] | None = None,
    work_items: list[dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
    confidence: float | None = None,
    query_class: str | None = None,
    pack: dict[str, Any] | None = None,
    answerability: dict[str, Any] | None = None,
    instructions: str | None = None,
) -> str:
    """Build the `[Prism context — …]` block. Returns "" when evidence is empty."""
    symbols = symbols or []
    memories = memories or []
    work_items = work_items or []
    warnings = warnings or []
    pack = pack or {}
    answerability = answerability or {}

    definitions = pack.get("definitions") or []
    if not symbols and not memories and not definitions:
        return ""

    rules = instructions or _DEFAULT_INSTRUCTIONS
    conf = f"confidence={confidence:.2f}" if isinstance(confidence, (int, float)) else None
    header_bits = [
        bit
        for bit in (
            project_name,
            f"class={query_class}" if query_class else None,
            conf,
            "insufficient" if answerability.get("answerable") is False else None,
        )
        if bit
    ]

    evidence_lines: list[str] = []
    for s in symbols[:10]:
        summary = s.get("summary")
        header = (
            f"- {s.get('qualified_name', '?')} "
            f"({s.get('file_path', '?')}:{s.get('lines', '?')})"
        )
        if summary:
            header = f"{header} — {summary}"
        code = s.get("code")
        evidence_lines.append(f"{header}\n```\n{code}\n```" if code else header)

    definition_lines: list[str] = []
    for d in definitions[:8]:
        header = (
            f"- {d.get('qualified_name') or d.get('kind') or 'def'} "
            f"({d.get('file_path', '?')}:{d.get('start_line', '?')}-{d.get('end_line', '?')})"
        )
        chunk = d.get("chunk_text")
        definition_lines.append(f"{header}\n```\n{chunk}\n```" if chunk else header)

    uncovered_src = (
        (pack.get("coverage") or {}).get("uncovered_entities")
        or answerability.get("missing_entities")
        or []
    )
    uncovered = [f"- {u}" for u in uncovered_src[:6]]

    uncovered_obl_src = (
        (pack.get("coverage") or {}).get("uncovered_obligations")
        or answerability.get("uncovered_obligations")
        or []
    )
    uncovered_obl: list[str] = []
    for u in uncovered_obl_src[:6]:
        if isinstance(u, str):
            uncovered_obl.append(f"- {u}")
        else:
            desc = u.get("description") if isinstance(u, dict) else None
            oid = (u.get("id") if isinstance(u, dict) else None) or "?"
            uncovered_obl.append(f"- {oid}{f': {desc}' if desc else ''}")

    memory_lines: list[str] = []
    for m in memories[:5]:
        who = f"[{m['provider']}] " if m.get("provider") else ""
        if m.get("kind") == "fact" or m.get("fact_text"):
            memory_lines.append(f"- FACT: {who}{m.get('fact_text') or m.get('text') or ''}")
        else:
            body = m.get("response_summary") or m.get("query_text") or ""
            memory_lines.append(f"- prior Q: {who}{body}")

    work_lines: list[str] = []
    for w in work_items[:4]:
        if w.get("kind") == "work_code_target":
            reason = w.get("reason")
            work_lines.append(
                f"- code target: {w.get('file_path') or '?'}"
                f"{f' ({reason})' if reason else ''}"
            )
        else:
            status = w.get("status")
            work_lines.append(
                f"- {w.get('key') or 'work'}: {w.get('title') or ''}"
                f"{f' [{status}]' if status else ''}"
            )

    warning_lines = [f"- {w}" for w in warnings[:4]]
    fact_lines = [m for m in memory_lines if "FACT:" in m]
    prior_lines = [m for m in memory_lines if "FACT:" not in m]

    sections = [f"RULES: {rules}"]
    if evidence_lines:
        sections.append("PRIMARY EVIDENCE:\n" + "\n\n".join(evidence_lines))
    if definition_lines:
        sections.append("DEFINITIONS (followed):\n" + "\n\n".join(definition_lines))
    if uncovered:
        sections.append("UNCOVERED ENTITIES:\n" + "\n".join(uncovered))
    if uncovered_obl:
        sections.append("UNCOVERED OBLIGATIONS:\n" + "\n".join(uncovered_obl))
    if fact_lines:
        sections.append("VERIFIED FACTS (Prism memory):\n" + "\n".join(fact_lines))
    if prior_lines:
        sections.append("RELATED PRIOR QUERIES (not authoritative):\n" + "\n".join(prior_lines))
    if work_lines:
        sections.append("RELATED WORK:\n" + "\n".join(work_lines))
    if warning_lines:
        sections.append("WARNINGS:\n" + "\n".join(warning_lines))

    header = " | ".join(header_bits)
    return (
        f"\n\n[Prism context — {header}]\n"
        + "\n\n".join(sections)
        + "\n[/Prism context]\n\n"
    )
