"""Execution contract composer — slim / heavy_fix / heavy_architect profiles."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from app.context.prompt_formatter import format_context_block
from app.control.contract_validate import truncate_contract_body
from app.control.localize import format_localize_block
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import BlastRadius, TaskIntent, TaskKind

_POLICIES = Path(__file__).resolve().parent / "policies"

# Soft token budgets (chars ≈ 4 * toks)
PROFILE_BUDGET_CHARS = {
    "slim": 6_000,
    "digest": 6_000,  # alias → slim
    "heavy_fix": 16_000,
    "heavy_architect": 32_000,
    "full": 32_000,
}


@lru_cache(maxsize=4)
def _load_policy(name: str) -> str:
    path = _POLICIES / name
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def contract_profile_for_provider(provider: str | None, *, intent: TaskIntent | None = None) -> str:
    """
    Profile matrix:
    - locate / explain / tiny fix → slim
    - fix medium → heavy_fix
    - implement / refactor / test medium|big → heavy_architect
    - grill / conf < 0.55 → full (+ grill)
    """
    if intent is None:
        p = (provider or "").strip().lower()
        if p in {"cursor", "mcp", "claude-code", "agent"}:
            return "slim"
        return "full"

    if intent.needs_grill or intent.confidence < 0.55:
        return "full"

    kind = intent.kind
    blast = intent.blast_radius

    if kind in {TaskKind.LOCATE, TaskKind.EXPLAIN}:
        return "slim"
    if kind == TaskKind.FIX:
        if blast == BlastRadius.TINY:
            return "slim"
        return "heavy_fix"
    if kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        if blast == BlastRadius.TINY and kind == TaskKind.TEST:
            return "slim"
        return "heavy_architect"
    if kind in {TaskKind.DOCS, TaskKind.CHORE}:
        return "slim"
    return "heavy_architect"


def _bullets(items: list[str], *, empty: str = "(none)") -> str:
    if not items:
        return empty
    return "\n".join(f"- {x}" for x in items if x)


def _iter_repo_map_items(repository_map: Any) -> list[Any]:
    if not repository_map:
        return []
    if isinstance(repository_map, list):
        return repository_map
    if isinstance(repository_map, dict):
        items: list[Any] = []
        for section in ("files", "symbols"):
            rows = repository_map.get(section) or []
            if isinstance(rows, list):
                items.extend(rows)
        return items
    return []


def _repo_map_lines(pack: dict[str, Any] | None, *, limit: int = 24) -> str:
    if not pack:
        return "(none)"
    rows = _iter_repo_map_items(pack.get("repository_map"))
    lines: list[str] = []
    for item in rows[:limit]:
        if isinstance(item, dict):
            fp = item.get("file_path") or item.get("path") or "?"
            note = item.get("summary") or item.get("role") or item.get("kind") or ""
            lines.append(f"- {fp}" + (f" — {note}" if note else ""))
        elif isinstance(item, str):
            lines.append(f"- {item}")
    if not lines:
        seen: set[str] = set()
        for section in ("primary_evidence", "related_evidence", "definitions"):
            for item in pack.get(section) or []:
                if not isinstance(item, dict):
                    continue
                fp = item.get("file_path") or item.get("path")
                if fp and fp not in seen:
                    seen.add(fp)
                    lines.append(f"- {fp}")
                if len(lines) >= limit:
                    break
    return "\n".join(lines) if lines else "(none)"


def _evidence_sections(pack: dict[str, Any] | None, *, max_chars: int = 3000) -> str:
    if not pack:
        return "(no pack)"
    definitions = pack.get("definitions") or []
    primary = pack.get("primary_evidence") or []
    block = ""
    if definitions or primary:
        symbols = []
        for it in primary[:10]:
            if not isinstance(it, dict):
                continue
            symbols.append(
                {
                    "qualified_name": it.get("qualified_name") or it.get("kind") or "symbol",
                    "file_path": it.get("file_path") or "?",
                    "lines": f"{it.get('start_line', '?')}-{it.get('end_line', '?')}",
                    "code": it.get("chunk_text") or it.get("snippet") or it.get("content"),
                    "summary": it.get("summary"),
                }
            )
        block = format_context_block(
            symbols=symbols or None,
            pack=pack,
            warnings=list(pack.get("warnings") or []),
            instructions="Use as anchors / evidence for the execution contract.",
        )
    if not block:
        parts: list[str] = []
        for label, key in (
            ("PRIMARY", "primary_evidence"),
            ("RELATED", "related_evidence"),
            ("DEFINITIONS", "definitions"),
        ):
            items = pack.get(key) or []
            if not items:
                continue
            parts.append(f"### {label}")
            for it in items[:8]:
                if not isinstance(it, dict):
                    continue
                fp = it.get("file_path") or "?"
                snip = (it.get("chunk_text") or it.get("snippet") or it.get("content") or "")[
                    :400
                ]
                parts.append(f"- {fp}\n{snip}" if snip else f"- {fp}")
        block = "\n".join(parts) if parts else "(thin pack)"
    if len(block) > max_chars:
        return block[: max_chars - 20] + "\n…[truncated]"
    return block


def _top_paths(pack: dict[str, Any] | None, *, limit: int = 5) -> str:
    if not pack:
        return "(none)"
    lines: list[str] = []
    seen: set[str] = set()
    for section in ("primary_evidence", "definitions", "related_evidence"):
        for it in pack.get(section) or []:
            if not isinstance(it, dict):
                continue
            fp = it.get("file_path")
            if not fp or fp in seen:
                continue
            seen.add(fp)
            start = it.get("start_line") or "?"
            end = it.get("end_line") or "?"
            lines.append(f"- {fp}:{start}-{end}")
            if len(lines) >= limit:
                return "\n".join(lines)
    return "\n".join(lines) if lines else "(none)"


def _change_plan_block(spec: ExecutionSpec, *, include_create: bool = True) -> str:
    parts = []
    if include_create:
        parts.append(f"CREATE:\n{_bullets(spec.create)}")
    parts.append(f"MODIFY (emit/wire):\n{_bullets(spec.modify)}")
    if spec.read_anchors:
        parts.append(f"READ_ANCHORS:\n{_bullets(spec.read_anchors)}")
    parts.append(f"DO NOT TOUCH:\n{_bullets(spec.do_not_touch)}")
    return "\n".join(parts)


def compose_slim_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
) -> str:
    # Stable policy prefix first (cache-friendly)
    rules = [
        "Follow CHANGE PLAN / LOCALIZE; cite paths.",
        "Locate/fix: evidence-first; fail loud if thin.",
        "Prefer Read/Edit on listed paths before Grep/Explore.",
        "On prism_context tool error: retry once; if empty, fail-open explore.",
        "Policies: Ponytail+Caveman (standing rules).",
    ]
    header = "# PRISM CONTRACT (slim)"
    if project_name:
        header += f"\nproject={project_name}"
    parts = [
        header,
        "## POLICY\n" + _bullets(rules),
        f"## TASK\n{query.strip()}",
        f"## INTENT\n{intent.kind.value} / {intent.blast_radius.value} / conf={intent.confidence:.2f}",
        "## LOCALIZE\n" + format_localize_block(localized_targets or []),
        "## CHANGE PLAN\n" + _change_plan_block(spec, include_create=bool(spec.create)),
        "## TOP PATHS\n" + _top_paths(pack, limit=5),
        "## MAP (compact)\n" + _repo_map_lines(pack, limit=8),
        "## VERIFY\n" + _bullets(spec.verify_steps),
    ]
    if uncovered:
        parts.insert(3, "## UNCOVERED\nThin pack — say UNCOVERED; do not invent modules. Prefer another prism_context or targeted Read.")
    if grounding_warnings:
        parts.append("## GROUNDING\n" + _bullets(grounding_warnings[:6]))
    return "\n\n".join(parts)


def compose_digest_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
) -> str:
    """Backward-compatible alias → slim."""
    return compose_slim_contract(
        query=query,
        intent=intent,
        pack=pack,
        spec=spec,
        grounding_warnings=grounding_warnings,
        localized_targets=localized_targets,
        project_name=project_name,
        uncovered=uncovered,
    )


def compose_heavy_fix_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
) -> str:
    caveman = _load_policy("caveman.md")
    evidence = _evidence_sections(pack, max_chars=5_000)
    repo_map = _repo_map_lines(pack, limit=16)
    rules = [
        "Evidence-first: answer from PRIMARY EVIDENCE / DEFINITIONS.",
        "Cite file paths and line ranges.",
        "Fail loud if evidence is thin — say UNCOVERED; do not invent modules.",
        "Minimal fix only — no drive-by refactors.",
        "On prism_context tool error: retry once; if empty, fail-open explore.",
        "Caveman: terse replies; code exact.",
    ]
    header = "# PRISM EXECUTION CONTRACT — HEAVY FIX"
    if project_name:
        header += f"\nproject={project_name}"
    parts = [
        header,
        "## POLICY\n" + _bullets(rules),
        "## COMMUNICATION\n" + caveman,
        f"## TASK\n{query.strip()}",
        f"## INTENT\nkind={intent.kind.value} blast={intent.blast_radius.value} "
        f"confidence={intent.confidence:.2f}",
        f"## GOAL\n{spec.goal}",
        "## APPROACH\n" + _bullets(spec.approach or ["Minimal patch on MODIFY"]),
        "## LOCALIZE\n" + format_localize_block(localized_targets or []),
        "## ASSUMPTIONS\n" + _bullets(spec.assumptions),
        "## UNKNOWNS\n" + _bullets(spec.unknowns),
        "## CHANGE PLAN\n" + _change_plan_block(spec, include_create=False),
        "## KEY SNIPPETS\n" + evidence,
        "## MAP\n" + repo_map,
        "## VERIFY\n" + _bullets(spec.verify_steps),
    ]
    if uncovered:
        parts.insert(4, "## UNCOVERED\nThin pack — fail loud; do not invent.")
    if grounding_warnings:
        parts.append("## GROUNDING WARNINGS\n" + _bullets(grounding_warnings))
    if intent.needs_grill and intent.grill_questions:
        parts.append("## GRILL\n" + _bullets(intent.grill_questions))
    return truncate_contract_body(
        "\n\n".join(parts), hard_cap=PROFILE_BUDGET_CHARS["heavy_fix"]
    )


def compose_locate_fix_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
) -> str:
    return compose_heavy_fix_contract(
        query=query,
        intent=intent,
        pack=pack,
        spec=spec,
        grounding_warnings=grounding_warnings,
        localized_targets=localized_targets,
        project_name=project_name,
        uncovered=uncovered,
    )


def compose_heavy_architect_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
    twin_block: str | None = None,
    change_set_block: str | None = None,
    skeletons_block: str | None = None,
    exemplar_block: str | None = None,
) -> str:
    """Dense senior-architect inject: policies first, then twin + change set + exemplars."""
    ponytail = _load_policy("ponytail.md")
    caveman = _load_policy("caveman.md")
    exemplars = exemplar_block or _evidence_sections(pack, max_chars=7_500)
    repo_map = _repo_map_lines(pack, limit=20)

    rules = [
        "Read CHANGE SET paths in order before Grep/Explore.",
        "MODIFY = emit/wire only; invent modules ONLY on CREATE.",
        "Complete CHANGE SET wires/tests — do not under-ship DONE WHEN.",
        "Clone TWIN wiring style when present.",
        "On prism_context tool error: retry once; if empty, fail-open explore.",
        "Caveman: terse status; code exact.",
    ]
    header = "# PRISM EXECUTION CONTRACT — HEAVY ARCHITECT"
    if project_name:
        header += f"\nproject={project_name}"

    twin_section = twin_block or "(no twin — use layout + CREATE)"
    cs_section = change_set_block or (
        f"CREATE:\n{_bullets(spec.create)}\n"
        f"EMIT/MODIFY:\n{_bullets(spec.modify)}\n"
        f"READ:\n{_bullets(spec.read_anchors)}"
    )
    skel = skeletons_block or _top_paths(pack, limit=12)

    parts = [
        header,
        "## POLICY (Ponytail)\n" + ponytail,
        "## POLICY (Caveman)\n" + caveman,
        "## RULES\n" + _bullets(rules),
        f"## TASK\n{query.strip()}",
        f"## INTENT\nkind={intent.kind.value} blast={intent.blast_radius.value} "
        f"confidence={intent.confidence:.2f} tier={intent.suggested_model_tier.value}",
        f"## GOAL\n{spec.goal}",
        "## ASSUMPTIONS\n" + _bullets(spec.assumptions),
        "## UNKNOWNS\n" + _bullets(spec.unknowns),
        "## TWIN\n" + twin_section,
        "## APPROACH\n" + _bullets(spec.approach),
        "## CHANGE SET\n" + cs_section,
        "## CHANGE PLAN\n"
        + f"CREATE (inventing modules OK only here):\n{_bullets(spec.create)}\n"
        + f"MODIFY (emit/wire):\n{_bullets(spec.modify)}\n"
        + f"READ_ANCHORS:\n{_bullets(spec.read_anchors)}\n"
        + f"DO NOT TOUCH:\n{_bullets(spec.do_not_touch)}\n"
        + "(Complete CHANGE SET — no fixed file ceiling)",
        "## LOCALIZE\n" + format_localize_block(localized_targets or []),
        "## SKELETONS\n" + skel,
        "## EXEMPLAR SNIPPETS\n" + exemplars,
        "## MAP\n" + repo_map,
        "## DONE WHEN\n" + _bullets(spec.done_when),
        "## VERIFY\n" + _bullets(spec.verify_steps),
        "## CONSTRAINTS\n" + _bullets(spec.constraints),
        "## OUT OF SCOPE\n" + _bullets(spec.out_of_scope),
        "## HOST RULES\n"
        + _bullets(
            [
                "Read CHANGE SET files in listed order before Grep/Glob/Task.",
                "Invent modules only on CREATE paths.",
                "Do not under-ship required wires/tests from CHANGE SET.",
            ]
        ),
        "## NOTE\n"
        "Do NOT treat as evidence-only locate. Implement using APPROACH + CREATE + EMIT. "
        "Inventing modules outside CREATE is forbidden.",
    ]
    if uncovered:
        parts.insert(
            5,
            "## UNCOVERED\nThin placement evidence — keep CREATE with ? paths; "
            "do not invent certainty. Explore READ / CHANGE SET first.",
        )
    if grounding_warnings:
        parts.append("## GROUNDING WARNINGS\n" + _bullets(grounding_warnings))
    if intent.needs_grill and intent.grill_questions:
        parts.append("## GRILL\n" + _bullets(intent.grill_questions))
    return truncate_contract_body(
        "\n\n".join(parts), hard_cap=PROFILE_BUDGET_CHARS["heavy_architect"]
    )


def compose_implement_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
    twin_block: str | None = None,
    change_set_block: str | None = None,
    skeletons_block: str | None = None,
    exemplar_block: str | None = None,
) -> str:
    return compose_heavy_architect_contract(
        query=query,
        intent=intent,
        pack=pack,
        spec=spec,
        grounding_warnings=grounding_warnings,
        localized_targets=localized_targets,
        project_name=project_name,
        uncovered=uncovered,
        twin_block=twin_block,
        change_set_block=change_set_block,
        skeletons_block=skeletons_block,
        exemplar_block=exemplar_block,
    )


def compose_contract(
    *,
    query: str,
    intent: TaskIntent,
    pack: dict[str, Any] | None,
    spec: ExecutionSpec,
    grounding_warnings: list[str] | None = None,
    profile: str = "full",
    localized_targets: list[dict[str, Any]] | None = None,
    project_name: str | None = None,
    uncovered: bool = False,
    twin_block: str | None = None,
    change_set_block: str | None = None,
    skeletons_block: str | None = None,
    exemplar_block: str | None = None,
) -> tuple[str, str]:
    kind = intent.contract_kind
    prof = (profile or "full").lower()
    if prof in {"digest", "slim"}:
        text = compose_slim_contract(
            query=query,
            intent=intent,
            pack=pack,
            spec=spec,
            grounding_warnings=grounding_warnings,
            localized_targets=localized_targets,
            project_name=project_name,
            uncovered=uncovered,
        )
        return text, kind
    if prof == "heavy_fix" or (prof == "full" and kind in {"locate", "fix"}):
        text = compose_heavy_fix_contract(
            query=query,
            intent=intent,
            pack=pack,
            spec=spec,
            grounding_warnings=grounding_warnings,
            localized_targets=localized_targets,
            project_name=project_name,
            uncovered=uncovered,
        )
        return text, kind
    if prof in {"heavy_architect", "full"} or kind not in {"locate", "fix"}:
        text = compose_heavy_architect_contract(
            query=query,
            intent=intent,
            pack=pack,
            spec=spec,
            grounding_warnings=grounding_warnings,
            localized_targets=localized_targets,
            project_name=project_name,
            uncovered=uncovered,
            twin_block=twin_block,
            change_set_block=change_set_block,
            skeletons_block=skeletons_block,
            exemplar_block=exemplar_block,
        )
        return text, kind
    text = compose_slim_contract(
        query=query,
        intent=intent,
        pack=pack,
        spec=spec,
        grounding_warnings=grounding_warnings,
        localized_targets=localized_targets,
        project_name=project_name,
        uncovered=uncovered,
    )
    return text, kind
