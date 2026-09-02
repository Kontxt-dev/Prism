"""Agentless hierarchy + AutoCodeRover stratified deepen."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.planning.ledger import PlanningLedger
from app.planning.status import STATUS_EXPLORING, STATUS_LOCATING


def repo_tree(files: list[dict[str, Any]] | list[str], *, max_dirs: int = 80) -> list[str]:
    dirs: dict[str, int] = defaultdict(int)
    for item in files:
        path = item.get("path") if isinstance(item, dict) else item
        path = str(path or "").replace("\\", "/")
        if not path:
            continue
        parts = path.split("/")
        for i in range(1, min(len(parts), 4)):
            dirs["/".join(parts[:i])] += 1
    ranked = sorted(dirs.items(), key=lambda kv: (-kv[1], kv[0]))
    return [d for d, _ in ranked[:max_dirs]]


def skeleton_from_hit(hit: dict[str, Any], *, body_chars: int = 400) -> dict[str, Any]:
    start = hit.get("start_line") or 1
    end = hit.get("end_line") or start
    return {
        "path": str(hit.get("file_path") or hit.get("path") or "").replace("\\", "/"),
        "name": hit.get("qualified_name") or hit.get("name"),
        "kind": hit.get("kind"),
        "signature": hit.get("signature") or "",
        "lines": f"{start}-{end}",
        "symbol_id": hit.get("symbol_id"),
        "summary": str(hit.get("summary") or ""),
        "file_role": str(hit.get("file_role") or ""),
        "community_id": hit.get("community_id"),
        "text": str(hit.get("chunk_text") or hit.get("body_snippet") or "")[: max(0, body_chars)],
    }


def locate_from_assembled(
    ledger: PlanningLedger,
    assembled: Any,
    *,
    files: list[dict[str, Any]] | list[str] | None = None,
    deepen: bool = False,
) -> list[dict[str, Any]]:
    """tree → seeds → skeletons → optional bodies. Callers are blast_radius."""
    ledger.status = STATUS_EXPLORING
    ledger.progress["locate_step"] = "tree"
    symbols = list(getattr(assembled, "symbols", None) or [])
    if not symbols and isinstance(assembled, dict):
        symbols = list(assembled.get("symbols") or [])
    file_rows = files or []
    ledger.progress["repo_tree"] = repo_tree(file_rows if file_rows else [s.get("file_path") for s in symbols])

    ledger.status = STATUS_LOCATING
    ledger.progress["locate_step"] = "seeds"
    seeds = []
    seen: set[str] = set()
    for hit in symbols:
        path = str(hit.get("file_path") or hit.get("path") or "").replace("\\", "/")
        sid = str(hit.get("symbol_id") or hit.get("hit_id") or path)
        key = sid or path
        if not key or key in seen:
            continue
        seen.add(key)
        seeds.append(hit)
    ledger.progress["seeds"] = [
        {"path": h.get("file_path") or h.get("path"), "symbol_id": h.get("symbol_id"), "name": h.get("name")}
        for h in seeds[:80]
    ]

    ledger.progress["locate_step"] = "skeletons"
    skeletons = [skeleton_from_hit(h) for h in seeds]
    ledger.progress["skeletons"] = skeletons[:80]
    from app.planning.file_cards import request_matches_existing_impl

    existing: list[str] = []
    request = ledger.original_request or ""
    for sk in skeletons:
        text = str(sk.get("text") or "")
        if request_matches_existing_impl(request, text):
            path = str(sk.get("path") or "").replace("\\", "/")
            if path:
                existing.append(path)
    ledger.progress["existing_impl_paths"] = existing

    if deepen:
        ledger.progress["locate_step"] = "bodies"
        bodies = [skeleton_from_hit(h, body_chars=2000) for h in seeds]
        ledger.progress["bodies"] = bodies[:80]
        ledger.progress["skeletons"] = bodies[:80]
        ledger.progress["locate_step"] = "callers"
    return seeds


def build_search_query(ledger: PlanningLedger) -> str:
    parts = [ledger.original_request]
    for fact in ledger.task_ledger.get("facts") or []:
        claim = str(fact.get("claim") or "").strip()
        if claim:
            parts.append(claim)
    for log in ledger.task_ledger.get("answer_log") or []:
        implies = str(log.get("implies") or "")
        if implies:
            parts.append(implies)
    reflection = str(ledger.progress.get("reflection") or "")
    if reflection:
        parts.append(reflection)
    return " ".join(p for p in parts if p).strip()
