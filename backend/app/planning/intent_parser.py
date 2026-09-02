"""Intent + two competing architecture sketches (ClarifyGPT)."""

from __future__ import annotations

import json
from typing import Any

from app.planning.gateway_prompts import INTENT_PROMPT
from app.planning.ledger import PlanningLedger

_FEATURE_VERBS = ("implement", "add", "create", "build", "introduce", "support")


def _seed_paths(hits: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for h in hits:
        p = str(h.get("file_path") or h.get("path") or "").replace("\\", "/")
        if p and p not in out:
            out.append(p)
    return out


def heuristic_intent(ledger: PlanningLedger, seed_hits: list[dict[str, Any]]) -> dict[str, Any]:
    paths = _seed_paths(seed_hits)
    q = ledger.original_request or ""
    lower = q.lower()
    change_type = "new_feature"
    if any(v in lower for v in ("fix", "bug", "broken")):
        change_type = "fix"
    elif any(v in lower for v in ("refactor", "cleanup")):
        change_type = "refactor"
    elif any(v in lower for v in _FEATURE_VERBS):
        change_type = "new_feature"
    a_files = paths[:6]
    b_files = paths[:6]
    a = {
        "name": "Extend existing modules",
        "summary": "Fold the feature into the seed files already retrieved.",
        "files": a_files,
    }
    b = {
        "name": "New sibling module following existing conventions",
        "summary": "Add a new file next to the closest analog rather than overloading a seed.",
        "files": a_files,
    }
    ledger.task_ledger["intent"] = {
        "goal": q.strip(),
        "change_type": change_type,
        "non_goals": [],
        "acceptance": [],
    }
    ledger.task_ledger["competing_designs"] = {"A": a, "B": b}
    return {"intent": ledger.task_ledger["intent"], "designs": {"A": a, "B": b}}


async def parse_intent(
    ledger: PlanningLedger,
    seed_hits: list[dict[str, Any]],
    *,
    gateway: Any | None = None,
    indexed_files: set[str] | None = None,
) -> dict[str, Any]:
    allowed = {p.replace("\\", "/") for p in (indexed_files or set())}
    seed_paths = _seed_paths(seed_hits)
    for p in seed_paths:
        allowed.add(p)

    parsed: dict[str, Any] | None = None
    if gateway is not None and hasattr(gateway, "complete_planning_json"):
        compact = [
            {
                "path": h.get("file_path") or h.get("path"),
                "name": h.get("qualified_name") or h.get("name"),
                "kind": h.get("kind"),
            }
            for h in seed_hits[:24]
        ]
        try:
            parsed = await gateway.complete_planning_json(
                INTENT_PROMPT.format(
                    request=ledger.original_request,
                    seeds=json.dumps(compact, ensure_ascii=False)[:6000],
                ),
                max_tokens=800,
            )
        except Exception:
            parsed = None

    if not isinstance(parsed, dict):
        return heuristic_intent(ledger, seed_hits)

    intent = parsed.get("intent") if isinstance(parsed.get("intent"), dict) else {}
    designs = parsed.get("competing_designs") or parsed.get("designs") or {}
    a = designs.get("A") or parsed.get("design_a") or {}
    b = designs.get("B") or parsed.get("design_b") or {}

    def _filter_files(design: dict[str, Any]) -> dict[str, Any]:
        files = []
        for p in design.get("files") or []:
            n = str(p).replace("\\", "/")
            if n in allowed or not allowed:
                files.append(n)
        out = dict(design)
        out["files"] = files
        out["name"] = str(design.get("name") or "")
        out["summary"] = str(design.get("summary") or "")
        return out

    a = _filter_files(a if isinstance(a, dict) else {})
    b = _filter_files(b if isinstance(b, dict) else {})
    if not a.get("name"):
        return heuristic_intent(ledger, seed_hits)
    ledger.task_ledger["intent"] = {
        "goal": str(intent.get("goal") or ledger.original_request),
        "change_type": str(intent.get("change_type") or "new_feature"),
        "non_goals": list(intent.get("non_goals") or []),
        "acceptance": list(intent.get("acceptance") or []),
    }
    ledger.task_ledger["competing_designs"] = {"A": a, "B": b}
    return {"intent": ledger.task_ledger["intent"], "designs": {"A": a, "B": b}}
