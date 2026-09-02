"""Select-only question compiler (Claude AskUserQuestion, no free-text)."""

from __future__ import annotations

import json
from typing import Any

from app.planning.gateway_prompts import QUESTION_PROMPT
from app.planning.ledger import PlanningLedger

REGENERATE_ID = "regenerate"
REGENERATE_OPTION = {
    "id": REGENERATE_ID,
    "label": "None of these — show different options",
    "description": "Do not type. We will re-search and propose a new option set for this concern.",
    "implies": "",
}


def _header(text: str) -> str:
    raw = (text or "Decision").strip()
    return raw[:12]


def _path_set_from_implies(implies: str) -> frozenset[str]:
    tokens = []
    for part in (implies or "").replace(",", " ").split():
        if "/" in part or part.endswith(".py") or part.endswith(".ts") or part.endswith(".tsx"):
            tokens.append(part.strip(".,;").replace("\\", "/"))
    return frozenset(tokens)


def _rejected_labels(ledger: PlanningLedger) -> set[str]:
    return {str(x).strip().lower() for x in (ledger.task_ledger.get("rejected_option_labels") or []) if x}


def drop_rejected_labels(options: list[dict[str, Any]], ledger: PlanningLedger) -> list[dict[str, Any]]:
    rejected = _rejected_labels(ledger)
    if not rejected:
        return options
    kept = [
        o
        for o in options
        if str(o.get("id") or "") == REGENERATE_ID or str(o.get("label") or "").strip().lower() not in rejected
    ]
    return kept if kept else options


def merge_duplicate_implies(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    seen: dict[frozenset[str], dict[str, Any]] = {}
    for opt in options:
        if str(opt.get("id") or "") == REGENERATE_ID:
            kept.append(opt)
            continue
        key = _path_set_from_implies(str(opt.get("implies") or ""))
        if key and key in seen:
            continue
        if key:
            seen[key] = opt
        kept.append(opt)
    return kept


def ensure_regenerate(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if any(str(o.get("id") or "") == REGENERATE_ID for o in options):
        return options
    return list(options) + [dict(REGENERATE_OPTION)]


def recommended_first(options: list[dict[str, Any]], recommended_id: str | None) -> list[dict[str, Any]]:
    if not recommended_id:
        return options
    rec = [o for o in options if str(o.get("id") or "") == recommended_id]
    rest = [o for o in options if str(o.get("id") or "") != recommended_id]
    regen = [o for o in rest if str(o.get("id") or "") == REGENERATE_ID]
    mid = [o for o in rest if str(o.get("id") or "") != REGENERATE_ID]
    return rec + mid + regen


def _heuristic_options(decision: dict[str, Any], ledger: PlanningLedger) -> list[dict[str, Any]]:
    concern = str(decision.get("concern") or "approach").lower()
    a = (ledger.task_ledger.get("competing_designs") or {}).get("A") or {}
    b = (ledger.task_ledger.get("competing_designs") or {}).get("B") or {}
    a_files = ", ".join((a.get("files") or [])[:4])
    b_files = ", ".join((b.get("files") or [])[:4])
    if "place" in concern or "placement" in concern:
        layer = concern.split()[0]
        return [
            {
                "id": "new_package",
                "label": f"New {layer} package (recommended)",
                "description": "Create a sibling package following existing folder conventions.",
                "implies": f"CREATE new {layer} module next to existing analog",
            },
            {
                "id": "extend_seed",
                "label": "Extend existing seed file",
                "description": f"Fold into {a_files or 'the retrieved module'} instead of a new file.",
                "implies": f"MODIFY {a_files or 'seed'}",
            },
            {
                "id": "worker_only",
                "label": "Worker-only (no API/UI)",
                "description": "Keep the change inside the worker/queue layer.",
                "implies": "MODIFY worker/queue files only",
            },
        ]
    return [
        {
            "id": "design_a",
            "label": f"{a.get('name') or 'Design A'} (recommended)",
            "description": str(a.get("summary") or "Follow existing seed modules."),
            "implies": f"MODIFY {a_files}" if a_files else "MODIFY seed files",
        },
        {
            "id": "design_b",
            "label": str(b.get("name") or "Design B"),
            "description": str(b.get("summary") or "Introduce a sibling module."),
            "implies": f"CREATE sibling; MODIFY {b_files}" if b_files else "CREATE sibling module",
        },
    ]


def heuristic_questions(ledger: PlanningLedger, *, batch: int = 3) -> list[dict[str, Any]]:
    decisions = list(ledger.task_ledger.get("open_decisions") or [])[: max(1, batch)]
    questions: list[dict[str, Any]] = []
    for decision in decisions:
        opts = _heuristic_options(decision, ledger)
        opts = drop_rejected_labels(merge_duplicate_implies(opts), ledger)
        if _rejected_labels(ledger) and all(
            str(o.get("label") or "").strip().lower() in _rejected_labels(ledger)
            for o in opts
            if str(o.get("id") or "") != REGENERATE_ID
        ):
            opts = [
                {
                    "id": "alt_policy",
                    "label": "Shared policy module (recommended)",
                    "description": "Create a sibling helper next to existing intelligence/queue utilities.",
                    "implies": "CREATE policy module; MODIFY seed files",
                },
                {
                    "id": "alt_inline",
                    "label": "Inline in the seed file only",
                    "description": "Keep the behavior inside the retrieved seed module.",
                    "implies": "MODIFY seed files",
                },
            ]
            opts = drop_rejected_labels(opts, ledger)
        rec = str(opts[0]["id"]) if opts else "design_a"
        opts = recommended_first(ensure_regenerate(opts), rec)
        qid = str(decision.get("id") or f"D{len(questions)+1}")
        questions.append(
            {
                "id": qid,
                "header": _header(str(decision.get("concern") or "Approach")),
                "question": (
                    f"{decision.get('why_blocking') or decision.get('concern') or 'Which approach?'} "
                    f"Choose one option."
                ).replace("..", "."),
                "multi_select": False,
                "recommended": rec,
                "options": opts,
            }
        )
    return questions


def validate_questions(
    questions: list[dict[str, Any]],
    *,
    batch: int = 3,
    ledger: PlanningLedger | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for q in questions[:batch]:
        opts = [o for o in (q.get("options") or []) if isinstance(o, dict)]
        if ledger is not None:
            opts = drop_rejected_labels(opts, ledger)
        product = [o for o in opts if str(o.get("id") or "") != REGENERATE_ID]
        if len(product) < 2:
            continue
        if len(product) > 4:
            product = product[:4]
        opts = recommended_first(ensure_regenerate(merge_duplicate_implies(product)), q.get("recommended"))
        out.append(
            {
                "id": str(q.get("id") or f"D{len(out)+1}"),
                "header": _header(str(q.get("header") or q.get("id") or "Decision")),
                "question": str(q.get("question") or "Which option?").rstrip()
                + ("" if str(q.get("question") or "").endswith("?") else "?"),
                "multi_select": bool(q.get("multi_select")),
                "recommended": str(q.get("recommended") or (product[0].get("id") if product else "")),
                "options": opts,
            }
        )
    return out


async def compile_questions(
    ledger: PlanningLedger,
    *,
    gateway: Any | None = None,
    batch: int = 3,
) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] | None = None
    if gateway is not None and hasattr(gateway, "complete_planning_json"):
        designs = ledger.task_ledger.get("competing_designs") or {}
        try:
            data = await gateway.complete_planning_json(
                QUESTION_PROMPT.format(
                    batch=batch,
                    decisions=json.dumps(ledger.task_ledger.get("open_decisions") or [], ensure_ascii=False)[:4000],
                    design_a=json.dumps(designs.get("A") or {}, ensure_ascii=False)[:2000],
                    design_b=json.dumps(designs.get("B") or {}, ensure_ascii=False)[:2000],
                    rejected=json.dumps(ledger.task_ledger.get("rejected_concerns") or []),
                    rejected_labels=json.dumps(ledger.task_ledger.get("rejected_option_labels") or []),
                ),
                max_tokens=1200,
            )
            if isinstance(data, dict) and isinstance(data.get("questions"), list):
                questions = data["questions"]
        except Exception:
            questions = None
    if not questions:
        questions = heuristic_questions(ledger, batch=batch)
    validated = validate_questions(questions, batch=batch, ledger=ledger)
    ledger.task_ledger["pending_questions"] = validated
    return validated
