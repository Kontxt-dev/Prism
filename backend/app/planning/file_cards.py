"""Fill per-file change/why/do_not/evidence from locate skeletons and indexed symbols."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.planning.ledger import PlanningLedger

BOILERPLATE_CHANGE = "Adapt this file to the requested feature"
_PLACEHOLDER_EV = re.compile(r":1-1$")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def excerpt_map(ledger: PlanningLedger) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for sk in ledger.progress.get("bodies") or ledger.progress.get("skeletons") or []:
        path = _norm(str(sk.get("path") or ""))
        if path and path not in out:
            out[path] = sk
    return out


def _request_tokens(request: str) -> set[str]:
    from app.planning.grounding import distinctive_tokens, is_high_df_token

    return {t.lower() for t in distinctive_tokens(request) if not is_high_df_token(t)}


def overlapping_symbols(text: str, request: str, *, names: list[str] | None = None) -> list[str]:
    req = _request_tokens(request)
    if not req:
        return []
    found: list[str] = []
    pool = list(names or [])
    pool.extend(_IDENT_RE.findall(text or ""))
    seen: set[str] = set()
    for ident in pool:
        low = ident.lower()
        if low in seen:
            continue
        if low in req or any(t in low or low in t for t in req if len(t) >= 4):
            seen.add(low)
            found.append(ident)
    return found[:8]


def request_matches_existing_impl(request: str, text: str, *, names: list[str] | None = None) -> bool:
    return bool(overlapping_symbols(text, request, names=names))


def enrich_file_cards(
    ledger: PlanningLedger,
    *,
    repo: Any | None = None,
    project_id: str = "",
) -> None:
    """Prefer evidence-backed cards over boilerplate MODIFY copy."""
    cs = ledger.task_ledger.get("change_set") or {}
    excerpts = excerpt_map(ledger)
    request = (ledger.original_request or "").strip()
    intent = ledger.task_ledger.get("intent") or {}
    goal = str(intent.get("goal") or request)
    existing: list[str] = list(ledger.progress.get("existing_impl_paths") or [])
    for bucket in ("modify", "wire"):
        for entry in cs.get(bucket) or []:
            path = _norm(str(entry.get("path") or ""))
            if not path:
                continue
            sk = excerpts.get(path) or {}
            text = str(sk.get("text") or "")
            names: list[str] = []
            if repo is not None and hasattr(repo, "list_symbols_in_file") and project_id:
                try:
                    names = [
                        str(s.get("name") or "")
                        for s in (repo.list_symbols_in_file(project_id, path, limit=40) or [])
                        if s.get("name")
                    ]
                except Exception:
                    names = []
            overlap = overlapping_symbols(text, request, names=names)
            summary = str(sk.get("summary") or "").strip()
            evidence = str(entry.get("evidence") or "")
            lines = str(sk.get("lines") or "")
            if lines and (not evidence or _PLACEHOLDER_EV.search(evidence) or evidence == path):
                entry["evidence"] = f"{path}:{lines}"
            elif not evidence:
                entry["evidence"] = path
            stem = Path(path).name
            if overlap:
                joined = ", ".join(overlap[:4])
                entry["why"] = f"already implements {joined}; extend"
                if summary:
                    entry["change"] = f"Extend `{stem}` ({summary[:120]}) for: {goal[:120]}"
                else:
                    entry["change"] = f"Extend existing {joined} in `{stem}` to cover: {goal[:180]}"
                entry["do_not"] = "Do not replace this implementation with a parallel module"
                if path not in existing:
                    existing.append(path)
                continue
            change = str(entry.get("change") or "").strip()
            if not change or change == BOILERPLATE_CHANGE or change == "Adapt for the feature":
                entry["change"] = (
                    f"Update `{stem}` using existing patterns in this file so it satisfies: {goal[:180]}"
                    if goal
                    else f"Update `{stem}` for the requested feature"
                )
            if not str(entry.get("why") or "").strip():
                entry["why"] = f"In-scope file `{stem}` for the requested feature"
            if bucket == "modify" and not str(entry.get("do_not") or "").strip():
                entry["do_not"] = "Do not rewrite unrelated neighboring behavior"
    ledger.progress["existing_impl_paths"] = existing
