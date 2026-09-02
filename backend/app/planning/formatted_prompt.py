"""Spec + Plan + Tasks fused into one formatted_prompt. No implementation bodies."""

from __future__ import annotations

import json
from typing import Any

from app.planning.ledger import LAYER_KEYS, PlanningLedger

REQUIRED_SECTIONS = (
    "Intent",
    "Decisions",
    "Architecture",
    "Complete CHANGE SET",
    "Per-file contract",
    "Task ladder",
    "Invariants / constraints",
    "Definition of done",
    "ABSTAIN",
)

UNRESOLVED_BANNER = "**Unresolved decisions (interview/inner stall).**"


def _lines_for_entries(title: str, entries: list[dict[str, Any]], *, kind: str) -> list[str]:
    out = [f"### {title}"]
    if not entries:
        out.append("- (none)")
        return out
    for e in entries:
        path = e.get("path") or ""
        if kind == "create":
            out.append(f"- `{path}`")
            out.append(f"  - purpose: {e.get('purpose') or ''}")
            out.append(f"  - pattern_from: `{e.get('pattern_from') or ''}`")
            if e.get("public_surface"):
                out.append("  - public_surface:")
                for sig in e.get("public_surface") or []:
                    out.append(f"    - `{sig}`")
            out.append(f"  - what_goes_here: {e.get('what_goes_here') or ''}")
            if e.get("wired_from"):
                out.append("  - wired_from: " + ", ".join(f"`{p}`" for p in e.get("wired_from") or []))
        elif kind == "read":
            out.append(f"- `{path}` — {e.get('why') or ''}")
        else:
            symbols = ", ".join(e.get("symbols") or []) or "(file-level)"
            out.append(f"- `{path}`")
            out.append(f"  - symbols: {symbols}")
            out.append(f"  - why: {e.get('why') or ''}")
            out.append(f"  - change: {e.get('change') or ''}")
            if e.get("do_not"):
                out.append(f"  - do_not: {e.get('do_not')}")
            if e.get("evidence"):
                out.append(f"  - evidence: {e.get('evidence')}")
    return out


def _task_ladder(
    cs: dict[str, list[dict[str, Any]]],
    *,
    winner: set[str] | None = None,
    distances: dict[str, int] | None = None,
) -> list[str]:
    from app.planning.constraints import is_generated_path

    winner = winner or set()
    dist_map = distances or {}

    def rank(path: str, verb: str) -> tuple:
        p = (path or "").lower()
        if is_generated_path(path):
            return (9, 99, path)
        if verb == "MODIFY" and path in winner:
            return (0, dist_map.get(path, 0), path)
        if verb == "MODIFY":
            return (1, dist_map.get(path, 0), path)
        if verb == "WIRE":
            return (2, dist_map.get(path, 0), path)
        if verb == "CREATE":
            return (3, dist_map.get(path, 0), path)
        return (4, dist_map.get(path, 0), path)

    items: list[tuple[tuple, str, str]] = []
    for bucket, verb in (("modify", "MODIFY"), ("wire", "WIRE"), ("create", "CREATE")):
        for e in cs.get(bucket) or []:
            path = str(e.get("path") or "")
            items.append((rank(path, verb), verb, path))
    items.sort(key=lambda x: x[0])
    lines = []
    for i, (_, verb, path) in enumerate(items, start=1):
        lines.append(f"{i}. {verb} `{path}`")
    if not lines:
        lines.append("1. Re-read the CHANGE SET — no ordered files were recorded.")
    return lines


def render_formatted_prompt(ledger: PlanningLedger, *, allow_abstain: bool = False) -> str:
    tl = ledger.task_ledger
    intent = tl.get("intent") or {}
    cs = tl.get("change_set") or {}
    designs = tl.get("competing_designs") or {}
    a, b = designs.get("A") or {}, designs.get("B") or {}

    decisions: list[str] = []
    seen_q: set[str] = set()
    for log in tl.get("answer_log") or []:
        if str(log.get("option_id") or "") == "regenerate":
            continue
        qid = str(log.get("question_id") or "")
        if qid and qid in seen_q:
            continue
        if qid:
            seen_q.add(qid)
        decisions.append(
            f"- (user) {qid} = {log.get('option_id')} — {log.get('implies') or ''}"
        )
    if not decisions:
        decisions.append("- (none recorded)")
    index_facts: list[str] = []
    for fact in tl.get("facts") or []:
        if str(fact.get("source") or "") == "user":
            continue
        src = str(fact.get("source") or "index")
        evidence = ", ".join(fact.get("evidence_paths") or []) or "(no path)"
        index_facts.append(f"- ({src}) {fact.get('claim')} — {evidence}")

    layers = []
    for key in LAYER_KEYS:
        row = (tl.get("layer_coverage") or {}).get(key) or {}
        layers.append(f"- {key}: {row.get('state')} — {row.get('reason')}")

    abstain_items: list[str] = []
    if allow_abstain:
        abstain_items.append(UNRESOLVED_BANNER)
        for d in tl.get("open_decisions") or []:
            abstain_items.append(f"- {d.get('id')}: {d.get('concern')} ({d.get('why_blocking')})")
        reflection = str(ledger.progress.get("reflection") or "").strip()
        if reflection:
            abstain_items.append(f"- inner: {reflection}")
        if len(abstain_items) == 1:
            abstain_items.append("- (no remaining open_decisions recorded; shipped after stall)")
    abstain_body = "\n".join(abstain_items) if abstain_items else "(empty)"

    parts: list[str] = [
        "# Implementation contract",
        "",
        f"Original request: {ledger.original_request}",
        "",
        "## Intent",
        f"- Goal: {intent.get('goal') or ledger.original_request}",
        f"- Change type: {intent.get('change_type') or 'new_feature'}",
        "- Non-goals: " + (", ".join(intent.get("non_goals") or []) or "(none)"),
        "- Acceptance:",
    ]
    acc = list(intent.get("acceptance") or [])
    parts.extend([f"  - {x}" for x in acc] if acc else ["  - (derive from CHANGE SET and decisions)"])
    if ledger.has_winning_design():
        wd = tl.get("winning_design") if isinstance(tl.get("winning_design"), dict) else {}
        win_name = (wd or {}).get("name") or a.get("name") or "Selected approach"
        win_summary = (wd or {}).get("summary") or a.get("summary") or ""
        arch_design = [
            f"- Winning design: {win_name} — {win_summary}",
            "- Design B: (rejected)",
        ]
    else:
        arch_design = [
            f"- Design A: {a.get('name') or '(unset)'} — {a.get('summary') or ''}",
            f"- Design B: {b.get('name') or '(unset)'} — {b.get('summary') or ''}",
        ]
    parts += [
        "",
        "## Decisions",
        *decisions,
        "",
        "## Architecture",
        *arch_design,
        "- Index facts:",
        *(index_facts or ["- (none)"]),
        "- Layer coverage:",
        *layers,
        "- Reuse existing utilities/types; match neighboring file conventions. Do not invent new frameworks.",
        "",
        "## Complete CHANGE SET",
        *_lines_for_entries("MODIFY", cs.get("modify") or [], kind="modify"),
        *_lines_for_entries("CREATE", cs.get("create") or [], kind="create"),
        *_lines_for_entries("WIRE", cs.get("wire") or [], kind="modify"),
        *_lines_for_entries("READ (do not edit)", cs.get("read") or [], kind="read"),
        "",
        "## Per-file contract",
    ]
    wrote_contract = False
    for bucket, verb in (("modify", "MODIFY"), ("create", "CREATE"), ("wire", "WIRE"), ("read", "READ")):
        for e in cs.get(bucket) or []:
            wrote_contract = True
            parts.append(f"### {verb} `{e.get('path')}`")
            if bucket == "create":
                parts.append(f"- What belongs here: {e.get('what_goes_here') or e.get('purpose') or ''}")
                parts.append(f"- Analog: `{e.get('pattern_from') or ''}`")
            else:
                parts.append(f"- What belongs here: {e.get('change') or e.get('why') or ''}")
                if e.get("do_not"):
                    parts.append(f"- Must not: {e.get('do_not')}")
            parts.append("")
    if not wrote_contract:
        parts.append("- No files were located before stall. Do not invent paths; re-index or answer remaining questions.")
        parts.append("")
    parts += [
        "## Task ladder",
        *_task_ladder(
            cs,
            winner={
                str(p).replace("\\", "/")
                for p in ((tl.get("winning_design") or {}).get("files") or [])
                if p
            }
            if isinstance(tl.get("winning_design"), dict)
            else set(),
            distances=ledger.progress.get("graph_distance") or {},
        ),
        "",
        "## Invariants / constraints",
        "- Use the project's existing logger, settings, and error patterns from analog files.",
        "- Do not add a new HTTP stack, ORM, or auth system unless the CHANGE SET says so.",
        "- Every CREATE file must follow pattern_from structure (imports, naming, tests).",
        "- Do not edit READ files.",
        "",
        "## Definition of done",
        "- Implement every MODIFY/CREATE/WIRE entry.",
        "- Add or update tests listed in the CHANGE SET.",
        "- Run the project's existing test command for the touched packages.",
        "",
        "## ABSTAIN",
        abstain_body,
        "",
    ]
    return "\n".join(parts)


def composer_context(ledger: PlanningLedger) -> str:
    """Signatures + analog excerpts + compact task_ledger. Not a RAG dump."""
    tl = ledger.task_ledger
    cs = tl.get("change_set") or {}
    lines = [
        "# Composer context (signatures + analog spans + ledger)",
        f"Original request: {ledger.original_request}",
        "",
        "## Signatures / excerpts",
    ]
    skeletons = ledger.progress.get("bodies") or ledger.progress.get("skeletons") or []
    if not skeletons:
        lines.append("- (none)")
    for sk in skeletons[:80]:
        path = sk.get("path") or ""
        sig = sk.get("signature") or sk.get("name") or ""
        excerpt = str(sk.get("text") or "")[:800]
        lines.append(f"- `{path}` {sig} {sk.get('lines') or ''}".rstrip())
        if excerpt:
            lines.append(f"  excerpt: {excerpt}")
    lines += ["", "## Symbol summaries (indexed)"]
    seen_sum: set[str] = set()
    for sk in skeletons[:30]:
        path = sk.get("path") or ""
        summary = str(sk.get("summary") or "").strip()
        if not path or not summary or path in seen_sum:
            continue
        seen_sum.add(path)
        lines.append(f"- `{path}`: {summary[:200]}")
    if len(seen_sum) == 0:
        lines.append("- (none)")
    lines += ["", "## CHANGE SET paths (complete list; quote only contract-relevant spans)"]
    any_path = False
    for bucket in ("modify", "create", "wire", "read"):
        for e in cs.get(bucket) or []:
            any_path = True
            analog = f" analog=`{e.get('pattern_from')}`" if e.get("pattern_from") else ""
            lines.append(f"- {bucket.upper()} `{e.get('path')}`{analog}")
            for sig in e.get("public_surface") or []:
                lines.append(f"  - `{sig}`")
            if e.get("change"):
                lines.append(f"  change: {e.get('change')}")
            if e.get("what_goes_here"):
                lines.append(f"  what_goes_here: {e.get('what_goes_here')}")
    if not any_path:
        lines.append("- (empty CHANGE SET)")
    compact = {
        "intent": tl.get("intent"),
        "facts": tl.get("facts"),
        "answer_log": tl.get("answer_log"),
        "open_decisions": tl.get("open_decisions"),
        "layer_coverage": tl.get("layer_coverage"),
        "design_diff": tl.get("design_diff"),
        "competing_designs": tl.get("competing_designs"),
        "winning_design": tl.get("winning_design"),
    }
    profile = ledger.progress.get("repo_profile") or {}
    lines += ["", "## repo_profile", json.dumps(profile, ensure_ascii=False)[:4000]]
    lines += ["", "## task_ledger", json.dumps(compact, ensure_ascii=False)[:40000]]
    return "\n".join(lines)
