"""ExecutionSpec builder — CREATE/EMIT partition + architect LLM with fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from app.control.create_plan import (
    detect_needs_create,
    partition_edit_targets,
    propose_create_paths,
)
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import BlastRadius, TaskIntent, TaskKind

logger = logging.getLogger(__name__)

ARCHITECT_LLM_TIMEOUT_SEC = 5.0


def _paths_from_pack(pack: dict[str, Any] | None) -> list[str]:
    if not pack:
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for section in ("primary_evidence", "related_evidence", "definitions"):
        for item in pack.get(section) or []:
            if not isinstance(item, dict):
                continue
            fp = item.get("file_path") or item.get("path")
            if fp and fp not in seen:
                seen.add(fp)
                paths.append(str(fp))
    repo_map = pack.get("repository_map")
    map_items: list[Any] = []
    if isinstance(repo_map, list):
        map_items = repo_map
    elif isinstance(repo_map, dict):
        for section in ("files", "symbols"):
            rows = repo_map.get(section) or []
            if isinstance(rows, list):
                map_items.extend(rows)
    for m in map_items:
        if isinstance(m, dict):
            fp = m.get("file_path") or m.get("path")
            if fp and fp not in seen:
                seen.add(fp)
                paths.append(str(fp))
        elif isinstance(m, str) and m not in seen:
            seen.add(m)
            paths.append(m)
    return paths


def build_spec_heuristic(
    query: str,
    intent: TaskIntent,
    *,
    pack: dict[str, Any] | None = None,
    localized_paths: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    indexed_paths: set[str] | None = None,
    approach: list[str] | None = None,
) -> ExecutionSpec:
    paths = list(localized_paths or []) or _paths_from_pack(pack)
    emit, read, _tagged = partition_edit_targets(
        localized_targets
        or [{"file_path": p, "role": "primary"} for p in paths],
        query=query,
        intent_kind=intent.kind.value,
        max_emit=4,
        max_read=8,
    )
    modify = emit[:4]
    create: list[str] = []
    do_not_touch: list[str] = []
    read_anchors = read[:8]

    if intent.kind in {TaskKind.LOCATE, TaskKind.EXPLAIN}:
        return ExecutionSpec(
            goal=query.strip()[:200] or "Locate / explain from evidence",
            constraints=["Answer from retrieved evidence only", "Cite paths + line ranges"],
            out_of_scope=["Code changes", "Invented modules"],
            done_when=["Named files/symbols that answer the question", "Or stated UNCOVERED"],
            assumptions=list(intent.assumptions),
            unknowns=list(intent.unknowns),
            modify=modify[:3] or paths[:3],
            read_anchors=read_anchors or paths[:5],
            max_files=0,
            max_new_files=0,
            verify_steps=["Evidence cites match answer"],
            approach=approach or [],
        )

    if intent.kind == TaskKind.FIX and intent.blast_radius == BlastRadius.TINY:
        return ExecutionSpec(
            goal=query.strip()[:200] or "Minimal fix",
            constraints=["Minimal patch", "No drive-by refactors"],
            out_of_scope=["New features", "Unrelated cleanup"],
            done_when=["Symptom resolved", "Existing tests still pass"],
            assumptions=list(intent.assumptions),
            unknowns=list(intent.unknowns),
            modify=modify[:2] or paths[:2],
            read_anchors=read_anchors,
            max_files=2,
            max_new_files=0,
            verify_steps=["Re-check stated failure path"],
            approach=approach or ["Minimal patch on MODIFY paths only"],
        )

    # Soft hints only — implement/refactor/test use evidence-sized change sets (no hard host ceiling)
    if intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        max_files = 24  # soft hint / pathological bound, not "touch at most"
        max_new = 3 if intent.blast_radius == BlastRadius.BIG else 2
    else:
        max_files = 3 if intent.blast_radius == BlastRadius.TINY else (
            5 if intent.blast_radius == BlastRadius.MEDIUM else 8
        )
        max_new = 0 if intent.kind == TaskKind.FIX else (
            1 if intent.blast_radius != BlastRadius.BIG else 3
        )

    unknowns = list(intent.unknowns)
    needs_create = detect_needs_create(
        query, pack=pack, intent_kind=intent.kind.value
    ) or (intent.kind == TaskKind.IMPLEMENT_NEW and max_new > 0)

    # CREATE always for implement_new when max_new > 0 (never gate on empty MODIFY)
    if intent.kind == TaskKind.IMPLEMENT_NEW and max_new > 0:
        create = propose_create_paths(
            query,
            paths or modify or read_anchors,
            max_new=max_new,
            indexed_paths=indexed_paths,
        )
        if "? exact CREATE path" not in unknowns:
            unknowns.append("? exact CREATE path (candidates prefixed with ?)")
    elif needs_create and max_new > 0 and intent.kind in {
        TaskKind.REFACTOR,
        TaskKind.TEST,
    }:
        create = propose_create_paths(
            query, paths or modify, max_new=max_new, indexed_paths=indexed_paths
        )

    done = ["Behavior matches goal", "No unrequested abstractions"]
    if intent.kind == TaskKind.TEST:
        done = ["Tests cover the stated behavior", "Tests follow project conventions"]
    elif intent.kind == TaskKind.DOCS:
        done = ["Docs accurate vs code", "No stale claims"]
    elif intent.kind == TaskKind.FIX:
        done = ["Symptom resolved", "No unrelated refactors"]
    elif intent.kind == TaskKind.IMPLEMENT_NEW:
        done = [
            "Behavior matches goal",
            "CHANGE SET wires + tests covered when present",
            "No unrequested abstractions",
        ]

    default_approach = approach or [
        "Read CHANGE SET / READ_ANCHORS in order before Grep",
        "Clone twin wiring style; implement CREATE then EMIT",
        "Cover tests/config roles from CHANGE SET — do not under-ship",
        "Stop when DONE WHEN met; no drive-by refactors",
    ]

    constraints = [
        "Follow Ponytail ladder",
        "MODIFY = emit/wire only; invent modules only on CREATE",
        "Complete the evidence-sized CHANGE SET (wires/tests); expand if DONE WHEN requires it",
    ]
    if intent.kind not in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        constraints.append(
            f"Prefer ≤{max_files} files; ≤{max_new} new files unless evidence requires more"
        )

    return ExecutionSpec(
        goal=query.strip()[:240] or "Implement scoped change",
        constraints=constraints,
        out_of_scope=["Unrelated refactors", "Drive-by dependency adds", "Demo/metrics unless asked"],
        done_when=done,
        assumptions=list(intent.assumptions),
        unknowns=unknowns,
        create=create,
        modify=modify,
        read_anchors=read_anchors,
        do_not_touch=do_not_touch,
        max_files=max_files,
        max_new_files=max_new,
        verify_steps=["Run relevant tests if available", "Sanity-check primary path"],
        approach=default_approach,
    )


def _parse_architect_json(raw: str, fallback: ExecutionSpec) -> ExecutionSpec | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    create = list(data.get("create") or fallback.create)
    modify = list(data.get("modify") or fallback.modify)
    approach = data.get("approach")
    if isinstance(approach, str):
        approach_list = [approach]
    elif isinstance(approach, list):
        approach_list = [str(x) for x in approach if x]
    else:
        approach_list = list(fallback.approach)
    read = list(data.get("read_anchors") or data.get("read") or fallback.read_anchors)
    return ExecutionSpec(
        goal=str(data.get("goal") or fallback.goal)[:240],
        constraints=list(data.get("constraints") or fallback.constraints),
        out_of_scope=list(data.get("out_of_scope") or fallback.out_of_scope),
        done_when=list(data.get("done_when") or fallback.done_when),
        assumptions=list(data.get("assumptions") or fallback.assumptions),
        unknowns=list(data.get("unknowns") or fallback.unknowns),
        create=create,
        modify=modify,
        read_anchors=read,
        do_not_touch=list(data.get("do_not_touch") or fallback.do_not_touch),
        max_files=int(data.get("max_files") or fallback.max_files),
        max_new_files=int(data.get("max_new_files") or fallback.max_new_files),
        verify_steps=list(data.get("verify_steps") or fallback.verify_steps),
        approach=approach_list or list(fallback.approach),
    )


async def _architect_llm_once(llm: Any, prompt: str) -> str | None:
    raw = await llm.complete(prompt)
    return raw if raw else None


async def build_execution_spec(
    query: str,
    intent: TaskIntent,
    *,
    pack: dict[str, Any] | None = None,
    llm: Any | None = None,
    localized_paths: list[str] | None = None,
    localized_targets: list[dict[str, Any]] | None = None,
    indexed_paths: set[str] | None = None,
    use_architect_llm: bool = False,
) -> tuple[ExecutionSpec, dict[str, Any]]:
    """
    Build ExecutionSpec. Returns (spec, meta) where meta has architect_llm_ms, architect_source.
    """
    meta: dict[str, Any] = {
        "architect_llm_ms": 0,
        "architect_source": "heuristic",
        "architect_retries": 0,
    }
    spec = build_spec_heuristic(
        query,
        intent,
        pack=pack,
        localized_paths=localized_paths,
        localized_targets=localized_targets,
        indexed_paths=indexed_paths,
    )
    if llm is None or not hasattr(llm, "complete"):
        return spec, meta
    if intent.kind in {TaskKind.LOCATE, TaskKind.EXPLAIN}:
        return spec, meta
    if intent.kind == TaskKind.FIX and intent.blast_radius == BlastRadius.TINY:
        return spec, meta
    if not use_architect_llm:
        return spec, meta

    path_hint = ", ".join((localized_paths or _paths_from_pack(pack))[:12])
    emit_hint = ", ".join(spec.modify[:8])
    read_hint = ", ".join(spec.read_anchors[:8])
    create_hint = ", ".join(spec.create[:4])
    prompt = (
        "You are a senior architect for a control-plane coding agent. "
        "Reply ONLY with JSON keys: goal, constraints, out_of_scope, done_when, "
        "assumptions, unknowns, approach (list of steps), create, modify, read_anchors, "
        "do_not_touch, max_files, max_new_files, verify_steps.\n"
        "Rules:\n"
        "- CREATE: proposed new file paths for greenfield modules (prefix ? if uncertain). "
        "Never leave create empty when implement_new needs new modules.\n"
        "- modify: EMIT/wire paths only (routers, services to hook) — not demos/metrics/admin.\n"
        "- read_anchors: placement/pattern files to read, not necessarily edit.\n"
        "- Prefer paths from hints; invent CREATE siblings of seed services.\n"
        f"Task: {query[:1000]}\n"
        f"Intent: {intent.kind.value} blast={intent.blast_radius.value}\n"
        f"Path hint: {path_hint or '(none)'}\n"
        f"Emit hint: {emit_hint or '(none)'}\n"
        f"Read hint: {read_hint or '(none)'}\n"
        f"Create seed: {create_hint or '(none)'}\n"
    )

    t0 = time.monotonic()
    raw: str | None = None
    try:
        raw = await asyncio.wait_for(
            _architect_llm_once(llm, prompt),
            timeout=ARCHITECT_LLM_TIMEOUT_SEC,
        )
    except asyncio.TimeoutError:
        logger.info("architect LLM timeout — using heuristic heavy plan")
        meta["architect_source"] = "heuristic_timeout"
        meta["architect_llm_ms"] = int((time.monotonic() - t0) * 1000)
        return spec, meta
    except Exception as exc:  # noqa: BLE001
        logger.debug("architect LLM error: %s", exc)
        meta["architect_source"] = "heuristic_error"
        meta["architect_llm_ms"] = int((time.monotonic() - t0) * 1000)
        return spec, meta

    parsed = _parse_architect_json(raw or "", spec)
    if parsed is None and raw:
        # Retry once with stricter prompt
        meta["architect_retries"] = 1
        strict = prompt + "\nSTRICT: valid JSON object only, no markdown fences."
        try:
            raw2 = await asyncio.wait_for(
                _architect_llm_once(llm, strict),
                timeout=ARCHITECT_LLM_TIMEOUT_SEC,
            )
            parsed = _parse_architect_json(raw2 or "", spec)
        except Exception as exc:  # noqa: BLE001
            logger.debug("architect LLM retry failed: %s", exc)
            parsed = None

    meta["architect_llm_ms"] = int((time.monotonic() - t0) * 1000)
    if parsed is None:
        meta["architect_source"] = "heuristic_bad_json"
        return spec, meta

    # Merge: if LLM emptied CREATE but heuristic had create, keep heuristic create
    if intent.kind == TaskKind.IMPLEMENT_NEW and not parsed.create and spec.create:
        parsed = parsed.model_copy(update={"create": list(spec.create)})
    if not parsed.approach and spec.approach:
        parsed = parsed.model_copy(update={"approach": list(spec.approach)})
    if not parsed.modify and spec.modify:
        parsed = parsed.model_copy(update={"modify": list(spec.modify)})
    meta["architect_source"] = "llm"
    return parsed, meta
