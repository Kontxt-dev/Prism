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
    for e in cs.get("create") or []:
        path = str(e.get("path") or "").replace("\\", "/")
        analog = str(e.get("pattern_from") or "").replace("\\", "/")
        if path in indexed:
            errors.append(f"CREATE path already exists: {path}")
        if not analog and path not in no_analog:
            errors.append(f"CREATE missing pattern_from: {path}")
        elif analog and analog not in indexed and path not in no_analog:
            errors.append(f"CREATE analog not in index: {analog}")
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
    from app.planning.completeness import layer_auditor_complete

    ok_layers, layer_fail = layer_auditor_complete(ledger)
    if not ok_layers:
        errors.extend(layer_fail)
    if "## ABSTAIN" in (text or ""):
        idx = text.find("## ABSTAIN")
        body = text[idx + len("## ABSTAIN") :].strip()
        empty = (not body) or body.lower() in {"(empty)", "- (none)", "none", "(none)"}
        if not empty and not allow_abstain and not ledger.task_ledger.get("allow_abstain_ship"):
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
