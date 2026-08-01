"""Control-plane orchestrator — intent → evidence → partition → architect → validate → contract."""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from uuid import UUID

from app.control.cache import cache_key, get_cached, query_fingerprint, set_cached
from app.control.change_plan import ground_change_plan
from app.control.contract_validate import (
    project_mismatch_warning,
    validate_and_repair_spec,
)
from app.control.contracts import compose_contract, contract_profile_for_provider
from app.control.create_plan import detect_needs_create, partition_edit_targets
from app.control.intent import capability_query_boost, normalize_phrasing, triage_intent
from app.control.llm_policy import should_call_intent_llm, should_call_spec_llm
from app.control.localize import localize_paths, localize_targets
from app.control.similar_feature import (
    build_change_set,
    change_set_to_spec_lists,
    exemplar_snippets_from_pack,
    find_similar_feature,
    format_change_set_block,
    format_skeletons_block,
    placement_search_boost,
)
from app.control.spec import build_execution_spec
from app.schemas.task_intent import TaskIntent, TaskKind

logger = logging.getLogger(__name__)


def retrieval_mode_for(intent: TaskIntent) -> str:
    if intent.kind == TaskKind.LOCATE:
        return "exact"
    if intent.kind == TaskKind.FIX:
        return "exact"
    if intent.kind in {TaskKind.EXPLAIN, TaskKind.DOCS, TaskKind.CHORE}:
        return "map"
    return "anchors"


def _pack_hash(pack: dict[str, Any] | None) -> str:
    if not pack:
        return "empty"
    try:
        primary = [
            (p.get("file_path"), p.get("start_line"), p.get("qualified_name"))
            for p in (pack.get("primary_evidence") or [])[:8]
            if isinstance(p, dict)
        ]
        raw = json.dumps(primary, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    except Exception:  # noqa: BLE001
        return "na"


def _is_uncovered(
    pack: dict[str, Any] | None,
    confidence: float,
    *,
    intent: TaskIntent | None = None,
    placement_confidence: float = 0.0,
) -> bool:
    """Locate: thin pack = uncovered. Implement: only if placement is also weak."""
    if intent and intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        if placement_confidence >= 0.55:
            return False
        primary = (pack or {}).get("primary_evidence") or []
        return len(primary) < 2 and placement_confidence < 0.45
    if confidence < 0.45:
        return True
    if not pack:
        return True
    primary = pack.get("primary_evidence") or []
    return len(primary) < 2


def _collect_indexed_paths(query_service: Any, project_id: UUID) -> set[str]:
    try:
        repo = getattr(query_service, "_repo", None)
        if repo is None or not hasattr(repo, "list_files"):
            return set()
        rows = repo.list_files(str(project_id))
        out: set[str] = set()
        for row in rows or []:
            if isinstance(row, dict) and row.get("path"):
                out.add(str(row["path"]).replace("\\", "/"))
            elif isinstance(row, str):
                out.add(row.replace("\\", "/"))
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("indexed_paths unavailable: %s", exc)
        return set()


def _calibrate_confidence(
    intent: TaskIntent,
    ret_conf: float,
    *,
    needs_create: bool,
    create_count: int,
    uncovered: bool,
    placement_confidence: float = 0.0,
) -> float:
    """Implement blends placement confidence; locate stays retrieval-heavy."""
    if intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        place = float(placement_confidence or 0.0)
        base = 0.35 * float(intent.confidence) + 0.25 * float(ret_conf) + 0.40 * place
        if needs_create and create_count == 0:
            base = min(base, 0.5)
        if needs_create and create_count > 0 and place >= 0.5:
            base = max(base, 0.55)
        if uncovered and place < 0.45:
            base = min(base, 0.55)
        return round(max(0.0, min(1.0, base)), 3)

    base = 0.55 * float(intent.confidence) + 0.45 * float(ret_conf)
    if uncovered:
        base = min(base, 0.5)
    if needs_create and create_count == 0:
        base = min(base, 0.45)
    if needs_create and create_count > 0:
        base = max(base, 0.55)
    return round(max(0.0, min(1.0, base)), 3)


async def compose_execution_contract(
    *,
    query: str,
    assembled: Any,
    llm: Any | None = None,
    indexed_paths: set[str] | None = None,
    project_name: str | None = None,
    intent: TaskIntent | None = None,
    contract_profile: str = "full",
    localized: list[dict[str, Any]] | None = None,
    agent_root_path: str | None = None,
    project_root_hint: str | None = None,
) -> dict[str, Any]:
    norm_q = normalize_phrasing(query) or query
    if intent is None:
        rule_intent = await triage_intent(norm_q, llm=None)
        use_llm = llm if should_call_intent_llm(rule_intent) else None
        intent = await triage_intent(norm_q, llm=use_llm) if use_llm else rule_intent

    pack = getattr(assembled, "pack", None) or {}
    if isinstance(assembled, dict):
        pack = assembled.get("pack") or {}

    targets = localized if localized is not None else localize_targets(pack, max_files=12)
    emit, read, tagged = partition_edit_targets(
        targets,
        query=norm_q,
        intent_kind=intent.kind.value,
        max_emit=12,
        max_read=16,
    )
    display_targets = tagged or targets

    needs_create = detect_needs_create(
        norm_q, pack=pack, intent_kind=intent.kind.value
    ) or intent.kind == TaskKind.IMPLEMENT_NEW

    twin = find_similar_feature(norm_q, pack)
    twin_cs = build_change_set(
        norm_q,
        pack,
        twin=twin,
        indexed_paths=indexed_paths,
        needs_create=needs_create
        and intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST},
    )
    cs_create, cs_emit, cs_read = change_set_to_spec_lists(twin_cs)
    # Prefer twin change-set paths when implement-like
    if intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR, TaskKind.TEST}:
        emit = cs_emit or emit
        read = list(dict.fromkeys(cs_read + read))
        seed_paths = emit or read or localize_paths(targets, limit=12)
    else:
        seed_paths = emit or read or localize_paths(targets)

    use_architect = should_call_spec_llm(intent)
    spec, arch_meta = await build_execution_spec(
        norm_q,
        intent,
        pack=pack,
        llm=llm if use_architect else None,
        localized_paths=emit or localize_paths(targets, limit=12),
        localized_targets=display_targets,
        indexed_paths=indexed_paths,
        use_architect_llm=use_architect,
    )

    # Merge twin CREATE/emit into spec when richer
    if cs_create and (not spec.create or len(cs_create) >= len(spec.create)):
        spec = spec.model_copy(update={"create": cs_create})
    if cs_emit and len(cs_emit) > len(spec.modify):
        spec = spec.model_copy(update={"modify": cs_emit})
    if cs_read and len(cs_read) > len(spec.read_anchors):
        spec = spec.model_copy(update={"read_anchors": cs_read})

    repaired, val_warnings, repair_count = validate_and_repair_spec(
        spec,
        intent=intent,
        query=norm_q,
        pack=pack,
        indexed_paths=indexed_paths,
        seed_paths=seed_paths,
    )
    if not repaired.read_anchors and read:
        repaired = repaired.model_copy(update={"read_anchors": read})
    if not repaired.modify and emit:
        repaired = repaired.model_copy(update={"modify": emit})

    grounded, gw = ground_change_plan(
        repaired, pack=pack, indexed_paths=indexed_paths
    )
    if needs_create and not grounded.create and repaired.create:
        grounded = grounded.model_copy(update={"create": list(repaired.create)})
        gw = list(gw) + ["restored CREATE after ground (needs_create)"]

    ret_conf = float(getattr(assembled, "confidence", 0.0) or 0.0)
    if isinstance(assembled, dict):
        ret_conf = float(assembled.get("confidence") or 0.0)
    place_conf = float(twin_cs.placement_confidence or 0.0)
    uncovered = _is_uncovered(
        pack,
        ret_conf,
        intent=intent,
        placement_confidence=place_conf,
    ) or (twin.kind == "none" and place_conf < 0.4)
    confidence = _calibrate_confidence(
        intent,
        ret_conf,
        needs_create=needs_create,
        create_count=len(grounded.create),
        uncovered=uncovered,
        placement_confidence=place_conf,
    )

    all_warnings = list(gw) + list(val_warnings) + list(twin_cs.warnings)
    mismatch = project_mismatch_warning(
        project_name=project_name,
        agent_root_path=agent_root_path,
        project_root_hint=project_root_hint,
    )
    if mismatch:
        all_warnings.append(mismatch)

    twin_block = (
        f"kind={twin.kind} label={twin.label or '—'}\n"
        f"{twin.why}\n"
        + "\n".join(f"- {p}" for p in twin.seed_paths[:6])
    )
    change_set_block = format_change_set_block(twin_cs)
    all_paths = [i.path for i in twin_cs.items]
    skeletons_block = format_skeletons_block(pack, all_paths)
    exemplar_block = exemplar_snippets_from_pack(
        pack, twin_cs.paths_for("emit") or twin.seed_paths
    )

    formatted, contract_kind = compose_contract(
        query=query,
        intent=intent,
        pack=pack,
        spec=grounded,
        grounding_warnings=all_warnings,
        profile=contract_profile,
        localized_targets=display_targets,
        project_name=project_name,
        uncovered=uncovered,
        twin_block=twin_block,
        change_set_block=change_set_block,
        skeletons_block=skeletons_block,
        exemplar_block=exemplar_block,
    )

    cs_summary = twin_cs.summary()
    anchors = {
        "repository_map": pack.get("repository_map") or [],
        "primary_paths": [
            p.get("file_path")
            for p in (pack.get("primary_evidence") or [])
            if isinstance(p, dict) and p.get("file_path")
        ][:12],
        "localized": display_targets[:8],
        "emit": emit,
        "read_anchors": grounded.read_anchors or read,
        "retrieval_mode": retrieval_mode_for(intent),
        "project_name": project_name,
        "needs_create": needs_create,
        "pack_hash": _pack_hash(pack),
        "twin": {
            "kind": twin.kind,
            "label": twin.label,
            "why": twin.why,
            "seeds": twin.seed_paths[:6],
        },
        "change_set": cs_summary,
    }

    return {
        "intent": intent.model_dump(),
        "spec": grounded.model_dump(),
        "anchors": anchors,
        "formatted_prompt": formatted,
        "contract_kind": contract_kind,
        "contract_profile": contract_profile,
        "confidence": confidence,
        "needs_grill": intent.needs_grill,
        "grill_questions": list(intent.grill_questions),
        "grounding_warnings": all_warnings,
        "retrieval_mode": retrieval_mode_for(intent),
        "query_fingerprint": query_fingerprint(norm_q),
        "localized": display_targets,
        "create_count": len(grounded.create),
        "architect_llm_ms": arch_meta.get("architect_llm_ms", 0),
        "architect_source": arch_meta.get("architect_source", "heuristic"),
        "validation_repairs": repair_count,
        "needs_create": needs_create,
        "uncovered": uncovered,
        "pack_hash": _pack_hash(pack),
        "twin": anchors["twin"],
        "change_set": cs_summary,
        "placement_confidence": place_conf,
    }


async def compose_from_assembler(
    *,
    assembler: Any,
    user_id: UUID,
    project_id: UUID,
    query: str,
    limit: int = 12,
    db_session: Any | None = None,
    llm: Any | None = None,
    project_name: str | None = None,
    provider: str = "chatgpt",
    query_service: Any | None = None,
    use_cache: bool = True,
    agent_root_path: str | None = None,
    project_root_hint: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    norm_q = normalize_phrasing(query) or query
    search_q = capability_query_boost(query)
    rule_intent = await triage_intent(norm_q, llm=None)
    use_llm = llm if should_call_intent_llm(rule_intent) else None
    intent = await triage_intent(norm_q, llm=use_llm) if use_llm else rule_intent
    # Single-shot place-then-plan: boost retrieval for implement behavior features
    if intent.kind in {TaskKind.IMPLEMENT_NEW, TaskKind.REFACTOR}:
        search_q = placement_search_boost(search_q)
    mode = retrieval_mode_for(intent)
    profile = contract_profile_for_provider(provider, intent=intent)

    ck = cache_key(
        project_id=str(project_id),
        query=norm_q,
        retrieval_mode=mode,
        contract_profile=profile,
        intent_kind=intent.kind.value,
    )
    if use_cache:
        cached = get_cached(ck)
        if cached and cached.get("contract") and cached.get("assembled_stub"):
            stub = cached["assembled_stub"]

            class _CachedAssembled:
                def __init__(self, s: dict[str, Any]) -> None:
                    self.symbols = s.get("symbols") or []
                    self.pack = s.get("pack") or {}
                    self.memories = s.get("memories") or []
                    self.work_items = s.get("work_items") or []
                    self.warnings = s.get("warnings") or []
                    self.confidence = float(s.get("confidence") or 0.0)
                    self.query_class = s.get("query_class")
                    self.instructions = s.get("instructions") or ""
                    self.answerability = s.get("answerability")
                    self.retrieval_trace = s.get("retrieval_trace") or {}
                    self._retrieved = s.get("retrieved") or {}

                def to_retrieved_context(self) -> dict[str, Any]:
                    return dict(self._retrieved)

            contract = dict(cached["contract"])
            contract["cache_hit"] = True
            return _CachedAssembled(stub), contract

    assemble_kwargs: dict[str, Any] = {
        "user_id": user_id,
        "project_id": project_id,
        "query": search_q,
        "limit": limit,
        "db_session": db_session,
        "retrieval_mode": mode,
        "task_intent": intent,
    }
    try:
        assembled = await assembler.assemble(**assemble_kwargs)
    except TypeError:
        assemble_kwargs.pop("task_intent", None)
        assemble_kwargs.pop("retrieval_mode", None)
        assembled = await assembler.assemble(**assemble_kwargs)

    qs = query_service or getattr(assembler, "_query", None)
    indexed = _collect_indexed_paths(qs, project_id) if qs else set()
    targets = localize_targets(getattr(assembled, "pack", None) or {})

    contract = await compose_execution_contract(
        query=query,
        assembled=assembled,
        llm=llm,
        indexed_paths=indexed or None,
        project_name=project_name,
        intent=intent,
        contract_profile=profile,
        localized=targets,
        agent_root_path=agent_root_path,
        project_root_hint=project_root_hint,
    )
    contract["cache_hit"] = False

    # Include pack_hash in cache identity for stale-plan protection on set
    if use_cache:
        retrieved = (
            assembled.to_retrieved_context()
            if hasattr(assembled, "to_retrieved_context")
            else {}
        )
        ck2 = cache_key(
            project_id=str(project_id),
            query=norm_q,
            retrieval_mode=mode,
            contract_profile=profile,
            intent_kind=intent.kind.value,
            pack_hash=contract.get("pack_hash"),
        )
        payload = {
            "contract": contract,
            "assembled_stub": {
                "symbols": list(getattr(assembled, "symbols", None) or []),
                "pack": getattr(assembled, "pack", None) or {},
                "memories": list(getattr(assembled, "memories", None) or []),
                "work_items": list(getattr(assembled, "work_items", None) or []),
                "warnings": list(getattr(assembled, "warnings", None) or []),
                "confidence": float(getattr(assembled, "confidence", 0) or 0),
                "query_class": getattr(assembled, "query_class", None),
                "instructions": getattr(assembled, "instructions", "") or "",
                "answerability": getattr(assembled, "answerability", None),
                "retrieval_trace": getattr(assembled, "retrieval_trace", None) or {},
                "retrieved": retrieved,
            },
        }
        set_cached(ck, payload)
        set_cached(ck2, payload)
    return assembled, contract
