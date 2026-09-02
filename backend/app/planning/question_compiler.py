"""Select-only question compiler (Claude AskUserQuestion, no free-text)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.planning.critic import canonicalize_axis, closed_axes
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


_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]+$")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


def _norm_path(path: str) -> str:
    return (path or "").replace("\\", "/").strip().strip(".,;()[]")


def _looks_like_path(token: str, *, suffixes: set[str] | None = None) -> bool:
    n = _norm_path(token)
    if not n:
        return False
    if "/" in n:
        return True
    suf = Path(n).suffix.lower() if "." in n else ""
    if suffixes and suf in suffixes:
        return True
    return bool(_FILE_EXT_RE.search(n))


def option_implies_paths(opt: dict[str, Any], *, indexed: set[str] | None = None) -> list[str]:
    raw = opt.get("implies_paths") if isinstance(opt, dict) else None
    if isinstance(raw, list) and raw:
        return [_norm_path(str(p)) for p in raw if _norm_path(str(p))]
    return paths_from_implies(str((opt or {}).get("implies") or ""), indexed=indexed)


def _path_set_from_implies(implies: str, *, indexed: set[str] | None = None) -> frozenset[str]:
    suffixes = {Path(p).suffix.lower() for p in (indexed or set()) if Path(p).suffix}
    tokens: list[str] = []
    text = implies or ""
    for m in _BACKTICK_RE.finditer(text):
        n = _norm_path(m.group(1))
        if n:
            tokens.append(n)
    cleaned = _BACKTICK_RE.sub(" ", text)
    for part in cleaned.replace(",", " ").split():
        n = _norm_path(part)
        if _looks_like_path(n, suffixes=suffixes):
            tokens.append(n)
        elif indexed and n in indexed:
            tokens.append(n)
    return frozenset(tokens)


def paths_from_implies(implies: str, *, indexed: set[str] | None = None) -> list[str]:
    return sorted(_path_set_from_implies(implies, indexed=indexed))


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
        key = frozenset(option_implies_paths(opt))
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


def _parent_in_index(path: str, indexed: set[str]) -> bool:
    """True when this path is a sibling of an already-indexed file (proposed CREATE)."""
    parent = str(Path(_norm_path(path)).parent).replace("\\", "/")
    if parent in {".", ""}:
        return False
    return any(str(Path(_norm_path(item)).parent).replace("\\", "/") == parent for item in indexed)


def _implies_grounded(opt: dict[str, Any], indexed: set[str] | None) -> bool:
    """Drop product options that name files this index does not have."""
    if not indexed:
        return True
    paths = option_implies_paths(opt, indexed=indexed)
    if not paths:
        return True
    for raw in paths:
        n = _norm_path(raw)
        if n in indexed or _parent_in_index(n, indexed):
            continue
        return False
    return True


def _winner_file_set(ledger: PlanningLedger | None) -> frozenset[str]:
    if ledger is None:
        return frozenset()
    wd = ledger.task_ledger.get("winning_design") or {}
    files = []
    if isinstance(wd, dict):
        files.extend(str(p).replace("\\", "/") for p in (wd.get("files") or []) if p)
        files.extend(paths_from_implies(str(wd.get("implies") or "")))
    return frozenset(p for p in files if p)


def _next_qid(ledger: PlanningLedger | None) -> str:
    tl = ledger.task_ledger if ledger is not None else {}
    seq = int(tl.get("question_seq") or 0) + 1
    if ledger is not None:
        ledger.task_ledger["question_seq"] = seq
    return f"D{seq}"


def _recommended_paths(question: dict[str, Any], opts: list[dict[str, Any]]) -> list[str]:
    rec = str(question.get("recommended") or "")
    for opt in opts:
        if str(opt.get("id") or "") == rec:
            return option_implies_paths(opt)
    product = [o for o in opts if str(o.get("id") or "") != REGENERATE_ID]
    return option_implies_paths(product[0]) if product else []


def _forbidden_axes(ledger: PlanningLedger | None) -> set[str]:
    if ledger is None:
        return set()
    brief = ledger.progress.get("planning_brief") or {}
    forbidden: set[str] = set()
    if isinstance(brief, dict):
        forbidden |= {str(a) for a in (brief.get("forbidden_axes") or []) if a}
    from app.planning.repo_profile import repo_profile_decided_axes

    profile = ledger.progress.get("repo_profile") or {}
    forbidden |= repo_profile_decided_axes(profile if isinstance(profile, dict) else None)
    return forbidden


def validate_questions(
    questions: list[dict[str, Any]],
    *,
    batch: int = 3,
    ledger: PlanningLedger | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_axes: set[str] = set()
    seen_files: set[frozenset[str]] = set()
    winner = _winner_file_set(ledger)
    indexed = None
    if ledger is not None:
        indexed = {str(p).replace("\\", "/") for p in (ledger.progress.get("indexed_paths") or []) if p}
    for q in questions[: max(1, batch) * 2]:
        if len(out) >= max(1, batch):
            break
        opts = [o for o in (q.get("options") or []) if isinstance(o, dict)]
        if ledger is not None:
            opts = drop_rejected_labels(opts, ledger)
        product = [o for o in opts if str(o.get("id") or "") != REGENERATE_ID]
        if len(product) < 3:
            continue
        if len(product) > 4:
            product = product[:4]
        for opt in product:
            if not opt.get("implies_paths"):
                opt["implies_paths"] = paths_from_implies(str(opt.get("implies") or ""), indexed=indexed)
        if indexed:
            product = [o for o in product if _implies_grounded(o, indexed)]
            if len(product) < 3:
                continue
        opts = recommended_first(ensure_regenerate(merge_duplicate_implies(product)), q.get("recommended"))
        rec_paths = frozenset(_recommended_paths(q, opts))
        if rec_paths and rec_paths in seen_files:
            continue
        if winner and rec_paths and rec_paths <= winner:
            continue
        if rec_paths:
            seen_files.add(rec_paths)
        axis = canonicalize_axis(
            str(q.get("concern") or q.get("question") or q.get("header") or q.get("id") or ""),
            explicit=str(q.get("axis") or "") or None,
        )
        if ledger is not None and axis in closed_axes(ledger):
            continue
        if ledger is not None and axis in _forbidden_axes(ledger):
            continue
        if ledger is not None and ledger.progress.get("retrieval_blocked"):
            continue
        if axis in seen_axes:
            continue
        seen_axes.add(axis)
        out.append(
            {
                "id": _next_qid(ledger),
                "header": _header(str(q.get("header") or q.get("id") or "Decision")),
                "question": str(q.get("question") or "Which option?").rstrip()
                + ("" if str(q.get("question") or "").endswith("?") else "?"),
                "axis": axis,
                "multi_select": bool(q.get("multi_select")),
                "recommended": str(q.get("recommended") or (product[0].get("id") if product else "")),
                "options": opts,
            }
        )
    return out
