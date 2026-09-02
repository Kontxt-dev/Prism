"""Second-pass critic: fail-loud, do not pretty-up a failing contract."""

from __future__ import annotations

import re
from typing import Any

from app.planning.formatted_prompt import REQUIRED_SECTIONS
from app.planning.ledger import PlanningLedger

_HEADING_RE = re.compile(r"^## (.+)$", re.M)
_FENCE_RE = re.compile(r"```(?:python|ts|tsx|js|go|rs)?\n([\s\S]*?)```", re.I)
_DEF_RE = re.compile(r"^\s*(def |class |function |export function |async def )", re.M)


def _indexed(files: set[str]) -> set[str]:
    return {p.replace("\\", "/") for p in files if p}


def structural_errors(text: str) -> list[str]:
    errors: list[str] = []
    headings = [m.group(1).strip() for m in _HEADING_RE.finditer(text or "")]
    for section in REQUIRED_SECTIONS:
        if section not in headings:
            errors.append(f"missing section: {section}")
            continue
        # empty body: heading followed immediately by next heading or EOF
        idx = (text or "").find(f"## {section}")
        if idx < 0:
            continue
        rest = (text or "")[idx + len(f"## {section}") :]
        nxt = re.search(r"\n## ", rest)
        body = rest[: nxt.start()] if nxt else rest
        if not body.strip() or body.strip() in {"(empty)", "- (none recorded)"}:
            if section == "ABSTAIN":
                continue
            if not body.strip():
                errors.append(f"empty section: {section}")
    for fence in _FENCE_RE.finditer(text or ""):
        block = fence.group(1) or ""
        if _DEF_RE.search(block) and len(block.strip().splitlines()) > 4:
            errors.append("implementation body in code fence")
            break
    return errors


def ledger_path_errors(ledger: PlanningLedger, indexed_files: set[str]) -> list[str]:
    indexed = _indexed(indexed_files)
    errors: list[str] = []
    cs = ledger.task_ledger.get("change_set") or {}
    for bucket in ("modify", "wire", "read"):
        for e in cs.get(bucket) or []:
            path = str(e.get("path") or "").replace("\\", "/")
            if path and path not in indexed:
                errors.append(f"invented {bucket} path: {path}")
    no_analog = ledger.no_analog_facts()
    from app.intelligence.test_paths import is_test_file

    for e in cs.get("create") or []:
        path = str(e.get("path") or "").replace("\\", "/")
        analog = str(e.get("pattern_from") or "").replace("\\", "/")
        if path in indexed:
            errors.append(f"CREATE path already exists: {path}")
        if not analog and path not in no_analog:
            errors.append(f"CREATE missing pattern_from: {path}")
        elif analog and analog not in indexed and path not in no_analog:
            errors.append(f"CREATE analog not in index: {analog}")
        if analog and (is_test_file(path) or str(e.get("purpose") or "").lower().startswith("test")):
            if analog not in indexed or not is_test_file(analog):
                errors.append(f"CREATE test analog is not an indexed test file: {analog or path}")
    return errors


def contract_policy_errors(ledger: PlanningLedger, *, allow_abstain: bool = False) -> list[str]:
    """Winner freeze, axis uniqueness, fanout, boilerplate change text."""
    from app.planning.constraints import is_generated_path

    errors: list[str] = []
    allow = allow_abstain
    cs = ledger.task_ledger.get("change_set") or {}
    from app.planning.critic import canonicalize_axis
    from app.planning.file_cards import BOILERPLATE_CHANGE
    from collections import defaultdict
    from pathlib import Path

    product_answers = [
        log
        for log in (ledger.task_ledger.get("answer_log") or [])
        if str(log.get("option_id") or "") != "regenerate"
    ]
    if product_answers:
        b_name = str(((ledger.task_ledger.get("competing_designs") or {}).get("B") or {}).get("name") or "")
        if b_name.strip().lower() != "(rejected)" and not ledger.has_winning_design():
            errors.append("winner not frozen")

    axes: list[str] = []
    for d in ledger.task_ledger.get("open_decisions") or []:
        axes.append(
            canonicalize_axis(
                str(d.get("concern") or d.get("id") or ""),
                explicit=str(d.get("axis") or "") or None,
            )
        )
    if len(axes) != len(set(axes)):
        errors.append("repeated open axis")

    cons = ledger.progress.get("constraints") or {}
    if cons.get("no_per_file_fanout"):
        by_dir: dict[str, list[str]] = defaultdict(list)
        for e in cs.get("modify") or []:
            path = str(e.get("path") or "").replace("\\", "/")
            if path:
                by_dir[str(Path(path).parent).replace("\\", "/")].append(path)
        for directory, paths in by_dir.items():
            limit = int(cons.get("max_sibling_modifies") or 1)
            if len(paths) > limit:
                errors.append(f"fanout constraint: {directory}")

    for e in cs.get("modify") or []:
        path = str(e.get("path") or "").replace("\\", "/")
        if path and is_generated_path(path):
            errors.append(f"MODIFY targets generated path: {path}")

    if not allow:
        for e in cs.get("modify") or []:
            change = str(e.get("change") or "").strip()
            path = str(e.get("path") or "")
            if not change or change == BOILERPLATE_CHANGE:
                errors.append(f"boilerplate change: {path}")

    from app.planning.semantic_parse import get_semantic_parse

    pattern = get_semantic_parse(ledger).decision_pattern
    if pattern.kind == "centralized_create":
        creates = [str(e.get("path") or "").replace("\\", "/") for e in (cs.get("create") or []) if e.get("path")]
        if not creates:
            errors.append("centralized_create pattern requires at least one CREATE path")
    return errors


def critique(
    text: str,
    ledger: PlanningLedger,
    *,
    indexed_files: set[str],
    allow_abstain: bool = False,
) -> tuple[bool, list[str]]:
    errors = structural_errors(text)
    errors.extend(ledger_path_errors(ledger, indexed_files))
    errors.extend(contract_policy_errors(ledger, allow_abstain=allow_abstain))
    from app.planning.completeness import grounding_complete

    ok_g, ground_fail = grounding_complete(ledger, indexed_files)
    if not ok_g:
        errors.extend(ground_fail)
    if "## ABSTAIN" in (text or ""):
        idx = text.find("## ABSTAIN")
        body = text[idx + len("## ABSTAIN") :].strip()
        empty = (not body) or body.lower() in {"(empty)", "- (none)", "none", "(none)"}
        if not empty and not allow_abstain:
            errors.append("ABSTAIN is non-empty")
    ok = not errors
    ledger.task_ledger["prompt_critic_passed"] = ok
    return ok, errors


async def critique_async(
    text: str,
    ledger: PlanningLedger,
    *,
    indexed_files: set[str],
    allow_abstain: bool = False,
    gateway: Any | None = None,
) -> tuple[bool, list[str]]:
    """Structural critic first; optional retrieval-model JSON overlay. Tests stay on critique()."""
    from app.planning.gateway_prompts import PROMPT_CRITIC_PROMPT

    ok, errors = critique(text, ledger, indexed_files=indexed_files, allow_abstain=allow_abstain)
    if gateway is None or not hasattr(gateway, "complete_planning_json"):
        return ok, errors
    try:
        data = await gateway.complete_planning_json(
            PROMPT_CRITIC_PROMPT.format(
                contract=(text or "")[:12000],
                allow_abstain=allow_abstain,
            ),
            max_tokens=800,
        )
    except Exception:
        return ok, errors
    if not isinstance(data, dict):
        return ok, errors
    extra = data.get("errors") or []
    if isinstance(extra, list):
        for item in extra:
            msg = str(item).strip()
            if msg and msg not in errors:
                errors.append(msg)
    if data.get("ok") is False and not errors:
        errors.append("prompt critic llm rejected the contract")
    ok = not errors
    ledger.task_ledger["prompt_critic_passed"] = ok
    return ok, errors
