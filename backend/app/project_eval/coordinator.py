"""Coordinator: code only. Stage order, budgets, cancel, persist at end."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.enums import IndexStatus
from app.core.logging import get_logger
from app.db.models.project import Project
from app.db.models.project_eval import (
    ProjectEvalFinding,
    ProjectEvalReproducer,
    ProjectEvalRun,
    ProjectEvalTriage,
)
from app.db.models.project_overlay import ProjectOverlay
from app.intelligence.dependencies import get_intelligence_repository
from app.intelligence.scanner import detect_language
from app.intelligence.services import QueryService
from app.observability import usage_context as uctx
from app.project_eval.candidates import extract_candidates, extract_stack_frame_candidates
from app.project_eval.diff import (
    filter_prefixes,
    neighbor_paths,
    overlay_changed_paths,
    require_diff_source,
    resolve_base_ref,
    two_hop_calls,
)
from app.project_eval.llm import LlmBudget
from app.project_eval.live import (
    LiveDeadline,
    body_matches_schema,
    call_agent,
    cli_argv_allowed,
    cli_argv_from_script,
    git_changed_files,
    cli_timeout_unknown_draft,
    hang_unknown_draft,
    is_loopback_url,
    join_loopback_url,
    listen_bases_from_candidates,
    oracle_from_fuzz,
    oracle_from_http,
    oracle_from_parallel_http,
    oracle_from_tests,
    oracle_from_typecheck,
    payload_kind,
    perf_unknown_draft,
    probe_urls_from_candidates,
    resolve_device,
    tests_actually_ran,
)
from app.project_eval.localize import (
    hop_neighbor_paths,
    localize,
    missing_tests_candidates,
    rank_entire_project_paths,
)
from app.project_eval.merge import apply_known_open, apply_regression, merge_findings
from app.project_eval.mutate import plan_mutants
from app.project_eval.paths import has_vendor_component, is_secret_path, posix_path
from app.project_eval.schemas import Candidate, EvidenceSpan, FindingDraft
from app.project_eval.shapes import (
    extract_openapi_paths,
    extract_schema_probe_cases,
    infer_shapes,
    package_bins,
    package_scripts,
    select_eval_manifests,
)
from app.project_eval.sources import reconstruct_file_text, splice_read_window, window_lines, line_ranges_to_bytes
from app.project_eval.stages import (
    run_architecture,
    run_contract,
    run_honesty,
    run_mapper,
    run_security,
    run_tests,
)
from app.project_eval.validate import validate_findings
from app.project_eval.verify import cite_or_drop, fingerprint, stamp_fingerprint
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.services.github_service import GitHubService

logger = get_logger(__name__)

TERMINAL = frozenset({"completed", "failed", "cancelled"})


def _bump_rpc(payload: dict[str, Any] | None, rpc_hits: int, skipped: list[str], name: str) -> int:
    if payload is None:
        return rpc_hits
    if payload.get("unknown_rpc"):
        skipped.append(name)
        return rpc_hits
    return rpc_hits + 1


def eval_settings_hash() -> str:
    payload = {
        "max_suspects": settings.project_eval_max_suspects,
        "max_suspects_full": settings.project_eval_max_suspects_full,
        "neighbor_cap": settings.project_eval_neighbor_cap,
        "max_llm": settings.project_eval_max_llm_calls,
        "max_llm_full": settings.project_eval_max_llm_calls_full,
        "validator_max": settings.project_eval_validator_max_findings,
        "max_mutants": settings.project_eval_max_mutants,
        "temp": settings.project_eval_llm_temperature,
        "http_probe_max_urls": settings.project_eval_http_probe_max_urls,
        "schema_probe_max_cases": settings.project_eval_schema_probe_max_cases,
        "test_timeout_sec": settings.project_eval_test_timeout_sec,
        "mutation_timeout_sec": settings.project_eval_mutation_timeout_sec,
        "job_timeout_sec": settings.project_eval_job_timeout_sec,
        "fuzz_seconds": settings.project_eval_fuzz_seconds,
        "fuzz_reproduce_n": settings.project_eval_fuzz_reproduce_n,
        "http_parallel_n": settings.project_eval_http_parallel_n,
        "collect_timeout_sec": settings.project_eval_collect_timeout_sec,
        "cli_timeout_sec": settings.project_eval_cli_timeout_sec,
        "http_timeout_sec": settings.project_eval_http_timeout_sec,
        "job_timeout_full_sec": settings.project_eval_job_timeout_full_sec,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def cancel_key(run_id: UUID) -> str:
    return f"project_eval:cancel:{run_id}"


def active_key(user_id: UUID, project_id: UUID, scope: str) -> str:
    return f"project_eval:active:{user_id}:{project_id}:{scope}"


def entire_lock_key(project_id: UUID) -> str:
    return f"project_eval:lock:entire:{project_id}"


async def is_cancelled(run_id: UUID) -> bool:
    from app.infrastructure.redis_client import get_redis

    return bool(await get_redis().exists(cancel_key(run_id)))


async def _clear_locks(run: ProjectEvalRun) -> None:
    from app.infrastructure.redis_client import get_redis

    redis = get_redis()
    await redis.delete(active_key(run.created_by, run.project_id, run.scope))
    if run.scope == "entire_project":
        await redis.delete(entire_lock_key(run.project_id))


def _source_map(intel, project_id: str, paths: list[str]) -> dict[str, str]:
    ids = intel.list_chunk_ids_for_paths(project_id, paths)
    chunks = intel.list_chunks_by_ids(project_id, ids)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in chunks:
        grouped[posix_path(str(row.get("file_path") or ""))].append(row)
    return {path: reconstruct_file_text(rows) for path, rows in grouped.items()}


def _hunks_from_git(payload: dict[str, Any] | None) -> dict[str, list[tuple[int, int]]]:
    out: dict[str, list[tuple[int, int]]] = {}
    if not payload:
        return out
    rows = payload.get("hunks")
    if isinstance(rows, dict):
        items = []
        for path, spans in rows.items():
            for span in spans or []:
                if isinstance(span, dict):
                    items.append({"path": path, **span})
                elif isinstance(span, (list, tuple)) and len(span) >= 2:
                    items.append({"path": path, "start": span[0], "end": span[1]})
        rows = items
    if not isinstance(rows, list):
        return out
    for span in rows:
        if not isinstance(span, dict):
            continue
        path = posix_path(str(span.get("path") or ""))
        if not path:
            continue
        start = int(span.get("start") or 1)
        end = int(span.get("end") or start)
        out.setdefault(path, []).append((start, max(start, end)))
    return out


def _ensure_windows(
    query: QueryService,
    project_id: UUID,
    overlay_id: UUID | None,
    source_by_path: dict[str, str],
    drafts: list[FindingDraft],
) -> None:
    seen: set[tuple[str, int, int]] = set()
    for draft in drafts:
        for span in draft.evidence:
            path = posix_path(span.path)
            key = (path, span.start_line, span.end_line)
            if key in seen:
                continue
            seen.add(key)
            if window_lines(source_by_path.get(path, ""), span.start_line, span.end_line).strip():
                continue
            try:
                hit = query.read_project_file(
                    project_id,
                    path=path,
                    start_line=span.start_line,
                    end_line=span.end_line,
                    overlay_project_id=overlay_id,
                )
            except Exception:
                continue
            if getattr(hit, "kind", None) != "content" or not getattr(hit, "lines", None):
                continue
            source_by_path[path] = splice_read_window(
                source_by_path.get(path, ""), list(hit.lines)
            )


def _insight_candidates(insights: dict[str, Any]) -> list[Candidate]:
    out: list[Candidate] = []
    for row in insights.get("god_nodes") or []:
        path = posix_path(str(row.get("file_path") or ""))
        if not path:
            continue
        out.append(
            Candidate(
                kind="god_node",
                path=path,
                start_line=1,
                end_line=1,
                symbol_qname=row.get("qualified_name"),
                extra={"edge_count": row.get("edge_count")},
            )
        )
    for row in insights.get("surprising_connections") or []:
        path = posix_path(str(row.get("file_path") or row.get("from_path") or ""))
        if not path:
            continue
        out.append(
            Candidate(
                kind="surprising_edge",
                path=path,
                start_line=1,
                end_line=1,
                symbol_qname=row.get("from_qname") or row.get("qualified_name"),
            )
        )
    return out


async def _update(session: AsyncSession, run: ProjectEvalRun, **fields: Any) -> None:
    for key, value in fields.items():
        setattr(run, key, value)
    run.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(run)


async def execute_run(session: AsyncSession, run_id: UUID) -> None:
    run = await session.get(ProjectEvalRun, run_id)
    if run is None:
        logger.warning("project_eval.run_missing", run_id=str(run_id))
        return
    if run.status in {"completed", "cancelled"}:
        return
    if run.status == "failed":
        from sqlalchemy import delete as sql_delete

        await session.execute(
            sql_delete(ProjectEvalFinding).where(ProjectEvalFinding.run_id == run.id)
        )
        run.status = "queued"
        run.error_text = None
        await session.commit()
        await session.refresh(run)
    project = await session.get(Project, run.project_id)
    if project is None:
        run.status = "failed"
        run.error_text = "Project missing"
        await session.commit()
        return

    timeout = (
        settings.project_eval_job_timeout_full_sec
        if run.scope == "entire_project"
        else settings.project_eval_job_timeout_sec
    )
    try:
        await asyncio.wait_for(_execute_body(session, run, project), timeout=timeout)
    except TimeoutError:
        await session.rollback()
        run = await session.get(ProjectEvalRun, run_id)
        if run is not None and run.status not in TERMINAL:
            run.status = "failed"
            run.error_text = "job timeout"
            await session.commit()
        if run is not None:
            await _clear_locks(run)
        return
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("project_eval.run_failed", run_id=str(run_id))
        await session.rollback()
        run = await session.get(ProjectEvalRun, run_id)
        if run is not None and run.status not in TERMINAL:
            run.status = "failed"
            run.error_text = str(exc)[:2000]
            await session.commit()
        if run is not None:
            await _clear_locks(run)
        raise


async def _execute_body(session: AsyncSession, run: ProjectEvalRun, project: Project) -> None:
    intel = get_intelligence_repository()
    query = QueryService(intel)
    overlay = None
    if run.overlay_project_id:
        overlay = (
            await session.execute(
                select(ProjectOverlay).where(
                    ProjectOverlay.overlay_project_id == run.overlay_project_id
                )
            )
        ).scalar_one_or_none()

    await _update(
        session,
        run,
        status="running",
        progress={"stage": "diff", "stages": [{"name": "diff", "status": "running"}]},
    )
    if await is_cancelled(run.id):
        await _update(session, run, status="cancelled")
        await _clear_locks(run)
        return

    parent_pid = str(run.project_id)
    device_id = await resolve_device(project, run.created_by, session)
    agent_present = device_id is not None
    rpc_hits = 0
    job_timeout = (
        settings.project_eval_job_timeout_full_sec
        if run.scope == "entire_project"
        else settings.project_eval_job_timeout_sec
    )
    live_deadline = LiveDeadline(job_timeout)
    perf: dict[str, Any] = {}
    coverage_unknown: bool | None = None
    hunks_by_path: dict[str, list[tuple[int, int]]] = {}

    changed: list[str] = []
    origin_head = None
    if agent_present and device_id is not None:
        origin = await call_agent(
            device_id,
            "git_changed_files",
            {"project_id": str(project.id), "base_ref": run.base_ref or "HEAD", "origin_head": True},
        )
        if origin is not None:
            rpc_hits += 1
            origin_head = origin.get("origin_head") or origin.get("head_ref")

    base_ref = resolve_base_ref(
        requested=run.base_ref,
        github_default_branch=project.github_default_branch,
        origin_head=origin_head,
    )
    run.base_ref = base_ref

    prefixes = list(run.path_prefixes or []) or None

    if run.scope == "my_changes":
        overlay_ready = bool(
            overlay is not None
            and run.overlay_project_id
            and (await session.get(Project, run.overlay_project_id)) is not None
            and (await session.get(Project, run.overlay_project_id)).index_status
            == IndexStatus.READY_SEMANTIC.value
        )
        agent_paths: list[str] = []
        if agent_present and device_id is not None:
            git = await git_changed_files(device_id, project.id, base_ref)
            if git is not None:
                rpc_hits += 1
                agent_paths = [posix_path(p) for p in (git.get("paths") or [])]
                hunks_by_path = _hunks_from_git(git)
                if git.get("head_ref") and not run.head_ref:
                    run.head_ref = str(git["head_ref"])
        github_clone = bool(project.github_repo_full_name)
        require_diff_source(
            overlay_ready=overlay_ready,
            agent_connected=agent_present and bool(agent_paths or device_id),
            github_clone=github_clone and bool(run.head_ref),
            head_ref=run.head_ref,
        )
        if overlay_ready and overlay is not None:
            overlay_hashes = intel.list_remote_hashes(str(run.overlay_project_id))
            parent_hashes = intel.list_remote_hashes(parent_pid)
            changed = overlay_changed_paths(
                overlay_hashes=overlay_hashes,
                parent_hashes=parent_hashes,
                agent_paths=agent_paths,
            )
            if overlay.git_branch and not run.head_ref:
                run.head_ref = overlay.git_branch
        elif agent_paths:
            changed = agent_paths
        elif github_clone and run.head_ref:
            gh = GitHubService(OAuthConnectionRepository(session))
            dest = gh.clone_path(project.user_id, project.id)
            changed_set, _deleted, _renames = await gh.diff_paths(
                repo_path=dest,
                base_sha=base_ref,
                head_sha=run.head_ref,
            )
            changed = sorted(posix_path(p) for p in (changed_set or set()))
        changed = [
            p for p in filter_prefixes(changed, prefixes) if not has_vendor_component(p)
        ]
    else:
        files = intel.list_files(parent_pid)
        changed = [
            posix_path(str(f.get("path") or ""))
            for f in files
            if f.get("path")
            and not has_vendor_component(str(f.get("path")))
            and not is_secret_path(str(f.get("path")))
        ]
        changed = filter_prefixes(changed, prefixes)

    snapshot_gen = project.index_generation
    merkle = overlay.last_merkle if overlay is not None else None
    run.index_generation = snapshot_gen
    run.overlay_merkle = merkle
    live_available = agent_present and rpc_hits > 0

    if run.scope == "my_changes" and not changed:
        summary = {
            "counts": {"fail": 0, "unknown": 0},
            "empty_diff": True,
            "live_available": live_available,
            "cached": False,
            "judged_files": 0,
            "source_files": 0,
            "settings_hash": eval_settings_hash(),
            "coverage_note": f"No unmerged files vs `{base_ref}`",
        }
        await _update(
            session,
            run,
            status="completed",
            changed_paths=changed,
            summary=summary,
            progress={"stage": "done", "stages": [{"name": "diff", "status": "done"}]},
        )
        await _clear_locks(run)
        return

    cap = (
        settings.project_eval_max_suspects_full
        if run.scope == "entire_project"
        else settings.project_eval_max_suspects
    )
    graph_pid = str(run.overlay_project_id or run.project_id)
    symbols = intel.list_active_symbols_detailed(graph_pid) or intel.list_active_symbols_detailed(parent_pid)
    edges = intel.list_active_edges(graph_pid) or intel.list_active_edges(parent_pid)
    insights_raw = query.get_insights(UUID(graph_pid) if run.overlay_project_id else project.id)
    insights = insights_raw if isinstance(insights_raw, dict) else {}

    if run.scope == "my_changes":
        seeds = list(changed)
        neighbors = neighbor_paths(seed_paths=seeds, edges=edges, symbols=symbols)
        run.changed_paths = changed
    else:
        seeds = rank_entire_project_paths(
            file_paths=changed,
            symbols=symbols,
            edges=edges,
            insights=insights,
            cap=cap * 2,
        )
        neighbors = neighbor_paths(seed_paths=seeds[:cap], edges=edges, symbols=symbols)
        run.changed_paths = seeds[:cap]
    indexed_paths = [
        posix_path(str(f.get("path") or ""))
        for f in intel.list_files(parent_pid)
        if f.get("path")
    ]
    suspect_paths = []
    seen: set[str] = set()
    for path in list(seeds) + neighbors:
        if path in seen:
            continue
        seen.add(path)
        suspect_paths.append(path)
    if run.scope == "entire_project":
        suspect_paths = suspect_paths[: cap * 2]

    source_by_path = _source_map(intel, graph_pid, suspect_paths)
    if graph_pid != parent_pid:
        parent_src = _source_map(intel, parent_pid, [p for p in suspect_paths if p not in source_by_path])
        source_by_path.update(parent_src)
    hop_extra = hop_neighbor_paths(
        seeds if run.scope == "my_changes" else seeds[:40],
        source_by_path,
        indexed_paths,
        cap=settings.project_eval_neighbor_cap,
    )
    missing_hops = [p for p in hop_extra if p not in seen]
    if missing_hops:
        source_by_path.update(_source_map(intel, graph_pid, missing_hops))
        if graph_pid != parent_pid:
            source_by_path.update(
                _source_map(intel, parent_pid, [p for p in missing_hops if p not in source_by_path])
            )
        for path in missing_hops:
            seen.add(path)
            suspect_paths.append(path)

    collected_tests: set[str] = set()
    tests_note = "not_run"
    typecheck_findings: list[FindingDraft] = []
    test_findings: list[FindingDraft] = []
    race_findings: list[FindingDraft] = []
    fuzz_findings: list[FindingDraft] = []
    test_hint = ""

    if agent_present and device_id is not None:
        await _update(session, run, progress={"stage": "live_tests", "stages": [
            {"name": "diff", "status": "done"},
            {"name": "live_tests", "status": "running"},
        ]})
        if live_deadline.allow("typecheck", settings.project_eval_test_timeout_sec):
            tc = await call_agent(
                device_id,
                "run_typecheck",
                {
                    "project_id": str(project.id),
                    "timeout_sec": settings.project_eval_test_timeout_sec,
                },
                timeout=float(settings.project_eval_test_timeout_sec) + 30,
            )
            rpc_hits = _bump_rpc(tc, rpc_hits, live_deadline.skipped, "typecheck")
            typecheck_findings = oracle_from_typecheck(tc, indexed_paths)

        collect_to = float(settings.project_eval_collect_timeout_sec) + 15
        tests = None
        has_go_mod = any(posix_path(p).rsplit("/", 1)[-1] == "go.mod" for p in indexed_paths)
        if has_go_mod:
            live_deadline.skipped.append("collect_go")
            test_hint = "go"
        elif live_deadline.allow("collect", settings.project_eval_collect_timeout_sec):
            tests = await call_agent(
                device_id,
                "run_tests",
                {
                    "project_id": str(project.id),
                    "collect_only": True,
                    "timeout_sec": settings.project_eval_collect_timeout_sec,
                },
                timeout=collect_to,
            )
            rpc_hits = _bump_rpc(tests, rpc_hits, live_deadline.skipped, "collect")
            test_hint = str((tests or {}).get("hint") or "")
            if test_hint == "go":
                live_deadline.skipped.append("collect_go")
                tests = None
            elif tests and tests.get("collected"):
                collected_tests = {posix_path(p) for p in tests["collected"]}
                tests_note = "collected"
            elif tests and (tests.get("empty_suite") or tests.get("exit_code") == 5):
                tests_note = "collected_empty"

        run_payload = None
        test_wall_start = time.monotonic()
        if tests_note != "collected_empty" and live_deadline.allow(
            "tests", settings.project_eval_test_timeout_sec
        ):
            run_payload = await call_agent(
                device_id,
                "run_tests",
                {
                    "project_id": str(project.id),
                    "collect_only": False,
                    "timeout_sec": settings.project_eval_test_timeout_sec,
                },
                timeout=float(settings.project_eval_test_timeout_sec) + 30,
            )
            rpc_hits = _bump_rpc(run_payload, rpc_hits, live_deadline.skipped, "tests")
            perf["test_wall_ms"] = int((time.monotonic() - test_wall_start) * 1000)
            if run_payload:
                test_hint = str(run_payload.get("hint") or test_hint)

        retry = None
        first_kind = payload_kind(run_payload)
        if first_kind == "fail" and live_deadline.allow(
            "tests_retry", settings.project_eval_test_timeout_sec
        ):
            retry = await call_agent(
                device_id,
                "run_tests",
                {
                    "project_id": str(project.id),
                    "collect_only": False,
                    "timeout_sec": settings.project_eval_test_timeout_sec,
                },
                timeout=float(settings.project_eval_test_timeout_sec) + 30,
            )
            rpc_hits = _bump_rpc(retry, rpc_hits, live_deadline.skipped, "tests_retry")
            test_findings, tests_note2 = oracle_from_tests(
                run_payload, indexed_paths, retry_payload=retry
            )
            if tests_note2 != "tests_unavailable":
                tests_note = tests_note2
        elif first_kind == "timeout":
            tests_note = "timeout"
            if live_deadline.allow("hang_confirm", settings.project_eval_test_timeout_sec):
                retry = await call_agent(
                    device_id,
                    "run_tests",
                    {
                        "project_id": str(project.id),
                        "collect_only": False,
                        "timeout_sec": settings.project_eval_test_timeout_sec,
                    },
                    timeout=float(settings.project_eval_test_timeout_sec) + 30,
                )
                rpc_hits = _bump_rpc(retry, rpc_hits, live_deadline.skipped, "hang_confirm")
                if payload_kind(retry) == "timeout":
                    hits, tests_note = oracle_from_tests(retry, indexed_paths)
                    test_findings = hits
                    if not hits:
                        path = changed[0] if changed else (indexed_paths[0] if indexed_paths else "")
                        if path:
                            test_findings = [hang_unknown_draft(path)]
                    tests_note = "timeout"
                else:
                    tests_note = "flaky"
            else:
                path = changed[0] if changed else (indexed_paths[0] if indexed_paths else "")
                if path:
                    test_findings = [hang_unknown_draft(path)]
        elif run_payload is not None:
            test_findings, tests_note2 = oracle_from_tests(run_payload, indexed_paths)
            if tests_note2 != "tests_unavailable":
                tests_note = tests_note2

        if (
            test_hint == "go"
            and tests_note
            not in {
                "timeout",
                "tests_unavailable",
                "skipped",
                "collected_empty",
                "passed_empty",
                "not_run",
                "flaky",
            }
            and live_deadline.allow("race", settings.project_eval_test_timeout_sec)
            and await is_cancelled(run.id) is False
        ):
            await _update(session, run, progress={"stage": "live_race", "stages": [
                {"name": "live_tests", "status": "done"},
                {"name": "live_race", "status": "running"},
            ]})
            race_first = await call_agent(
                device_id,
                "run_tests",
                {
                    "project_id": str(project.id),
                    "collect_only": False,
                    "race": True,
                    "timeout_sec": settings.project_eval_test_timeout_sec,
                },
                timeout=float(settings.project_eval_test_timeout_sec) + 30,
            )
            rpc_hits = _bump_rpc(race_first, rpc_hits, live_deadline.skipped, "race")
            race_retry = None
            if payload_kind(race_first) == "race" and live_deadline.allow(
                "race_retry", settings.project_eval_test_timeout_sec
            ):
                race_retry = await call_agent(
                    device_id,
                    "run_tests",
                    {
                        "project_id": str(project.id),
                        "collect_only": False,
                        "race": True,
                        "timeout_sec": settings.project_eval_test_timeout_sec,
                    },
                    timeout=float(settings.project_eval_test_timeout_sec) + 30,
                )
                rpc_hits = _bump_rpc(race_retry, rpc_hits, live_deadline.skipped, "race_retry")
            if payload_kind(race_first) == "race" and payload_kind(race_retry) == "race":
                hits, _ = oracle_from_tests(race_retry, indexed_paths)
                race_findings.extend(hits)

        if live_deadline.allow("fuzz", settings.project_eval_fuzz_seconds + 15) and not await is_cancelled(
            run.id
        ):
            await _update(session, run, progress={"stage": "live_fuzz", "stages": [
                {"name": "live_tests", "status": "done"},
                {"name": "live_fuzz", "status": "running"},
            ]})

            corpus_rows = (
                await session.execute(
                    select(ProjectEvalReproducer).where(
                        ProjectEvalReproducer.project_id == run.project_id,
                        ProjectEvalReproducer.live_source == "fuzz",
                    )
                )
            ).scalars().all()
            corpus = [
                bytes(row.blob).decode("latin1")
                for row in corpus_rows
                if row.blob
            ][:20]
            fuzz_start = time.monotonic()
            fuzz = await call_agent(
                device_id,
                "run_fuzz",
                {
                    "project_id": str(project.id),
                    "timeout_sec": settings.project_eval_fuzz_seconds,
                    "seed": 1337,
                    "reproduce_n": settings.project_eval_fuzz_reproduce_n,
                    "changed_paths": changed[:40],
                    "corpus": corpus,
                },
                timeout=float(settings.project_eval_fuzz_seconds) + 40,
            )
            rpc_hits = _bump_rpc(fuzz, rpc_hits, live_deadline.skipped, "fuzz")
            perf["fuzz_ms"] = int((time.monotonic() - fuzz_start) * 1000)
            fuzz_findings.extend(
                oracle_from_fuzz(
                    fuzz,
                    indexed_paths,
                    changed[0] if changed else (indexed_paths[0] if indexed_paths else ""),
                )
            )
            crash_sha = str((fuzz or {}).get("crash_sha256") or "")
            blob = str((fuzz or {}).get("crash_input") or "")[
                : settings.project_eval_reproducer_max_bytes
            ]
            if crash_sha and blob and fuzz_findings and fuzz_findings[0].verdict == "fail":
                path = fuzz_findings[0].evidence[0].path if fuzz_findings[0].evidence else ""
                if path and not is_secret_path(path):
                    prev_sha = {r.input_sha256 for r in corpus_rows}
                    if crash_sha in prev_sha:
                        for d in fuzz_findings:
                            d.regression = "known_open"
                    else:
                        stmt = (
                            pg_insert(ProjectEvalReproducer)
                            .values(
                                id=uuid4(),
                                project_id=run.project_id,
                                fingerprint=fuzz_findings[0].fingerprint or "",
                                input_sha256=crash_sha,
                                live_source="fuzz",
                                blob=blob.encode("latin1", errors="replace")[
                                    : settings.project_eval_reproducer_max_bytes
                                ],
                            )
                            .on_conflict_do_nothing(
                                constraint="uq_project_eval_reproducers_sha"
                            )
                            .returning(ProjectEvalReproducer.id)
                        )
                        inserted = (await session.execute(stmt)).first()
                        if inserted is None:
                            for d in fuzz_findings:
                                d.regression = "known_open"

    live_available = agent_present and rpc_hits > 0

    if await is_cancelled(run.id):
        await _update(session, run, status="cancelled")
        await _clear_locks(run)
        return

    await _update(session, run, progress={"stage": "candidates", "stages": [
        {"name": "diff", "status": "done"},
        {"name": "candidates", "status": "running"},
    ]})

    walk_paths = suspect_paths[: cap * 2] if run.scope == "entire_project" else suspect_paths
    changed_set = set(changed if run.scope == "my_changes" else [])
    all_candidates: list[Candidate] = []
    unparsed: list[str] = []
    for path in walk_paths:
        text = source_by_path.get(path, "")
        lang = detect_language(path) or ""
        found = extract_candidates(
            path,
            text,
            language=lang or None,
            changed=path in changed_set,
            hunks=hunks_by_path.get(path),
            collected_test_paths=collected_tests or None,
        )
        if any(c.kind == "unparsed_file" for c in found) and lang:
            unparsed.append(lang)
        all_candidates.extend(found)

    all_candidates.extend(_insight_candidates(insights))
    if run.scope == "entire_project":
        all_candidates.extend(
            missing_tests_candidates(
                symbols, edges, paths=set(walk_paths), cap=30
            )
        )
    for draft in typecheck_findings + test_findings:
        if draft.evidence:
            all_candidates.extend(
                extract_stack_frame_candidates([draft.evidence[0].path], draft.evidence[0].path)
            )

    seed_qnames = [c.symbol_qname for c in all_candidates if c.symbol_qname][:80]
    by_qname = {str(row.get("qualified_name") or ""): row for row in symbols}
    for src, dst in two_hop_calls(seed_qnames=seed_qnames, edges=edges, symbols=symbols):
        row = by_qname.get(src) or by_qname.get(dst) or {}
        path = posix_path(str(row.get("file_path") or ""))
        start = int(row.get("start_line") or 1)
        end = int(row.get("end_line") or start)
        all_candidates.append(
            Candidate(
                kind="call_graph_slice",
                path=path or (changed[0] if changed else "unknown"),
                start_line=start,
                end_line=end,
                symbol_qname=src,
                extra={"callee": dst},
            )
        )

    secret_findings: list[FindingDraft] = []
    for path in walk_paths:
        if is_secret_path(path):
            secret_findings.append(
                FindingDraft(
                    title=f"Secret path excluded from LLM: {path}",
                    body="Path is on the secret denylist. Not sent to Gemini. Confirm it is not committed.",
                    severity="high",
                    area="security",
                    verdict="unknown",
                    candidate_kind="unparsed_file",
                    evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
                    how_to_verify="Confirm the file is gitignored and not present in the index.",
                    stage="security",
                )
            )
            stamp_fingerprint(secret_findings[-1])

    # Manifests may not be in the suspect set — pull OpenAPI/CLI recipes from inventory.
    all_files = intel.list_files(parent_pid)
    extra_manifests = select_eval_manifests(
        [posix_path(str(f.get("path") or "")) for f in all_files]
    )
    source_by_path.update(_source_map(intel, parent_pid, extra_manifests))
    shapes = infer_shapes(candidates=all_candidates, file_texts=source_by_path)
    run.shapes = shapes

    search_hits = []
    try:
        summary = " ".join(changed[:20])
        if summary:
            search_hits = await query.search(
                project.id,
                summary[:500],
                overlay_project_id=run.overlay_project_id,
                limit=20,
                mode="hybrid",
            )
    except Exception as exc:
        logger.info("project_eval.search_skipped", error=str(exc))

    localized = localize(
        file_paths=walk_paths,
        symbols=symbols,
        candidates=all_candidates,
        source_by_path=source_by_path,
        max_suspects=cap,
        search_hits=search_hits,
        hunks_by_path=hunks_by_path,
        source_file_count=len(intel.list_files(parent_pid)),
    )
    try:
        repo_map = query.get_repo_map(
            UUID(graph_pid) if run.overlay_project_id else project.id,
            seed_paths=list(seeds)[:20],
            limit_files=cap,
            limit_symbols=40,
        )
        by_path: dict[str, list[str]] = {}
        for row in repo_map.get("symbols") or []:
            if not isinstance(row, dict):
                continue
            path = posix_path(str(row.get("file_path") or ""))
            qname = str(row.get("qualified_name") or "")
            if path and qname:
                by_path.setdefault(path, []).append(qname)
        for loc_file in localized.files:
            extra_skel = by_path.get(loc_file.path) or []
            if extra_skel and not loc_file.skeleton:
                loc_file.skeleton = extra_skel[:40]
    except Exception as exc:
        logger.info("project_eval.repo_map_skipped", error=str(exc))
    judged = localized.candidates

    max_llm = (
        settings.project_eval_max_llm_calls_full
        if run.scope == "entire_project"
        else settings.project_eval_max_llm_calls
    )
    budget = LlmBudget(remaining=max_llm)
    user_id = str(run.created_by)
    project_id = str(run.project_id)
    corr = str(run.id)

    if await is_cancelled(run.id):
        budget.cancelled = True
        await _update(session, run, status="cancelled")
        await _clear_locks(run)
        return

    await _update(session, run, progress={"stage": "specialists", "stages": [
        {"name": "diff", "status": "done"},
        {"name": "candidates", "status": "done"},
        {"name": "specialists", "status": "running"},
    ]})

    map_out = await run_mapper(
        candidates=judged,
        shapes=shapes,
        unparsed=sorted(set(unparsed)),
        budget=budget,
        user_id=user_id,
        project_id=project_id,
        correlation_id=corr,
    )
    if await is_cancelled(run.id):
        budget.cancelled = True
        await _update(session, run, status="cancelled")
        await _clear_locks(run)
        return
    probe_extra = list(map_out.get("probe_urls") or []) + extract_openapi_paths(
        source_by_path, max_urls=settings.project_eval_http_probe_max_urls
    )

    stage_kwargs = {
        "candidates": judged,
        "localized": localized,
        "budget": budget,
        "user_id": user_id,
        "project_id": project_id,
        "correlation_id": corr,
        "query_service": query,
        "overlay_project_id": run.overlay_project_id,
    }
    honesty, contract, tests_s, arch, secu = await asyncio.gather(
        run_honesty(**stage_kwargs),
        run_contract(**stage_kwargs),
        run_tests(**stage_kwargs),
        run_architecture(**stage_kwargs),
        run_security(**stage_kwargs),
    )
    specialist_drafts = honesty + contract + tests_s + arch + secu

    if await is_cancelled(run.id):
        await _update(session, run, status="cancelled")
        await _clear_locks(run)
        return

    triage_rows = (
        await session.execute(
            select(ProjectEvalTriage).where(ProjectEvalTriage.project_id == run.project_id)
        )
    ).scalars().all()
    fp_notes = [r.note or r.fingerprint for r in triage_rows if r.status == "false_positive"]
    triage_by_fp = {r.fingerprint: r.status for r in triage_rows}

    _ensure_windows(
        query, project.id, run.overlay_project_id, source_by_path, specialist_drafts
    )
    validated = await validate_findings(
        specialist_drafts,
        source_by_path=source_by_path,
        budget=budget,
        user_id=user_id,
        project_id=project_id,
        correlation_id=corr,
        false_positive_notes=[n for n in fp_notes if n],
        max_findings=settings.project_eval_validator_max_findings,
    )

    promoted: list[FindingDraft] = []
    for draft, val_verdict in validated:
        result = cite_or_drop(
            draft,
            source_by_path=source_by_path,
            specialist_verdict=draft.verdict,
            validator_verdict=val_verdict,
        )
        if result is not None:
            promoted.append(result)

    # Unevaluated leftover candidates → unknown cards (no silent green)
    unevaluated = 0
    leftover_kinds: list[str] = []
    candidates_sent_to_specialist = min(len(judged), 12)
    findings_judged = len(promoted)
    if budget.remaining <= 0:
        unevaluated = max(0, len(judged) - findings_judged)
        leftover_kinds = sorted({c.kind for c in judged[:20] if c.kind})
        for cand in judged[:20]:
            if not cand.path or cand.start_line < 1:
                continue
            promoted.append(
                FindingDraft(
                    title=f"Unevaluated candidate ({cand.kind})",
                    body="LLM budget hit before this candidate was judged.",
                    severity="info",
                    area="honesty",
                    verdict="unknown",
                    candidate_kind=cand.kind,
                    evidence=[
                        EvidenceSpan(
                            path=cand.path,
                            start_line=cand.start_line,
                            end_line=cand.end_line,
                            snippet="",
                        )
                    ],
                    how_to_verify="Re-run eval with a higher LLM budget or narrower path_prefixes.",
                    stage="coordinator",
                    fingerprint=fingerprint(
                        area="honesty",
                        path=cand.path,
                        symbol_qname=cand.symbol_qname,
                        candidate_kind=cand.kind,
                        start_byte=cand.start_byte,
                        start_line=cand.start_line,
                    ),
                )
            )

    live_findings: list[FindingDraft] = []
    live_findings.extend(typecheck_findings)
    live_findings.extend(test_findings)
    live_findings.extend(race_findings)
    live_findings.extend(fuzz_findings)
    _ensure_windows(
        query,
        project.id,
        run.overlay_project_id,
        source_by_path,
        live_findings,
    )
    oracled: list[FindingDraft] = []
    for draft in live_findings:
        oracle = draft.verdict == "fail"
        kept = cite_or_drop(
            draft,
            source_by_path=source_by_path,
            specialist_verdict="fail" if oracle else "unknown",
            validator_verdict="fail" if oracle else "unknown",
            oracle_fail=oracle,
        )
        if kept is not None:
            oracled.append(kept)
    live_findings = oracled

    listen_bases = listen_bases_from_candidates(judged)
    sequential_http: list[dict[str, Any]] = []
    connected_urls: list[str] = []
    http_ms: list[int] = []
    if agent_present and device_id is not None and live_deadline.allow(
        "http", float(settings.project_eval_http_timeout_sec) * 2
    ):
        await _update(session, run, progress={"stage": "live_http", "stages": [
            {"name": "specialists", "status": "done"},
            {"name": "live_http", "status": "running"},
        ]})
        urls = probe_urls_from_candidates(
            judged,
            probe_extra,
            max_urls=settings.project_eval_http_probe_max_urls,
        )
        http_to = float(settings.project_eval_http_timeout_sec) + 10
        for url in urls:
            if await is_cancelled(run.id):
                break
            if not is_loopback_url(url):
                continue
            if not live_deadline.allow("http", settings.project_eval_http_timeout_sec):
                break
            first = await call_agent(
                device_id,
                "http_probe",
                {
                    "project_id": str(project.id),
                    "url": url,
                    "timeout_sec": settings.project_eval_http_timeout_sec,
                },
                timeout=http_to,
            )
            rpc_hits = _bump_rpc(first, rpc_hits, live_deadline.skipped, "http")
            if first:
                sequential_http.append(first)
                if first.get("ms") is not None:
                    http_ms.append(int(first.get("ms") or 0))
                if first.get("connected"):
                    connected_urls.append(url)
            second = None
            if first and first.get("connected") and int(first.get("status") or 0) >= 500:
                second = await call_agent(
                    device_id,
                    "http_probe",
                    {
                        "project_id": str(project.id),
                        "url": url,
                        "timeout_sec": settings.project_eval_http_timeout_sec,
                    },
                    timeout=http_to,
                )
                rpc_hits = _bump_rpc(second, rpc_hits, live_deadline.skipped, "http_retry")
                if (
                    second is None
                    or second.get("refused")
                    or second.get("timeout")
                    or not second.get("connected")
                    or int(second.get("status") or 0) < 500
                ):
                    continue
            path = next(
                (c.path for c in judged if c.kind == "http_entrypoint" and c.path),
                changed[0] if changed else "unknown",
            )
            hit = oracle_from_http(second or first, path)
            if hit:
                kept = cite_or_drop(
                    hit,
                    source_by_path=source_by_path,
                    specialist_verdict="fail",
                    validator_verdict="fail",
                    oracle_fail=True,
                )
                if kept:
                    live_findings.append(kept)

        cases = extract_schema_probe_cases(
            source_by_path, max_cases=settings.project_eval_schema_probe_max_cases
        )
        for case in cases:
            if await is_cancelled(run.id):
                break
            url = join_loopback_url(str(case.get("url") or ""), listen_bases)
            if not url or not is_loopback_url(url):
                continue
            if not live_deadline.allow("schema", settings.project_eval_http_timeout_sec):
                break
            probed = await call_agent(
                device_id,
                "http_probe",
                {
                    "project_id": str(project.id),
                    "url": url,
                    "timeout_sec": settings.project_eval_http_timeout_sec,
                },
                timeout=http_to,
            )
            rpc_hits = _bump_rpc(probed, rpc_hits, live_deadline.skipped, "schema")
            if not probed:
                continue
            schema_ok = body_matches_schema(probed.get("body"), case.get("schema"))
            payload = dict(probed)
            if schema_ok is not None:
                payload["schema_ok"] = schema_ok
            path = next(
                (c.path for c in judged if c.kind in {"http_entrypoint", "schema_symbol"} and c.path),
                changed[0] if changed else "unknown",
            )
            hit = oracle_from_http(payload, path)
            if hit:
                kept = cite_or_drop(
                    hit,
                    source_by_path=source_by_path,
                    specialist_verdict="fail",
                    validator_verdict="fail",
                    oracle_fail=True,
                )
                if kept:
                    live_findings.append(kept)

        if connected_urls and live_deadline.allow("http_parallel", settings.project_eval_http_timeout_sec + 5):
            par_params = {
                "project_id": str(project.id),
                "urls": connected_urls[: settings.project_eval_http_probe_max_urls],
                "concurrency": settings.project_eval_http_parallel_n,
                "timeout_sec": settings.project_eval_http_timeout_sec,
            }
            par_timeout = float(settings.project_eval_http_timeout_sec) + 20
            par = await call_agent(device_id, "http_probe_parallel", par_params, timeout=par_timeout)
            rpc_hits = _bump_rpc(par, rpc_hits, live_deadline.skipped, "http_parallel")
            results = list((par or {}).get("results") or [])
            path = connected_urls[0]
            hit = oracle_from_parallel_http(sequential_http, results, path)
            if hit:
                # Fail only if both repeats exceed the sequential 5xx/hang baseline.
                confirmed = False
                if live_deadline.allow("http_parallel_retry", settings.project_eval_http_timeout_sec + 5):
                    par2 = await call_agent(
                        device_id, "http_probe_parallel", par_params, timeout=par_timeout
                    )
                    rpc_hits = _bump_rpc(par2, rpc_hits, live_deadline.skipped, "http_parallel_retry")
                    results2 = list((par2 or {}).get("results") or [])
                    confirmed = oracle_from_parallel_http(sequential_http, results2, path) is not None
                if confirmed:
                    kept = cite_or_drop(
                        hit,
                        source_by_path=source_by_path,
                        specialist_verdict="fail",
                        validator_verdict="fail",
                        oracle_fail=True,
                    )
                    if kept:
                        live_findings.append(kept)

        if http_ms:
            ordered = sorted(http_ms)
            perf["http_p95_ms"] = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]

    scripts = package_scripts(source_by_path)
    cli_cmds: list[str] = []
    if scripts.get("cli"):
        cli_cmds.append(str(scripts["cli"]))
    cli_cmds.extend(list(map_out.get("cli_commands") or [])[:3])
    cli_cmds.extend(package_bins(source_by_path))
    if agent_present and device_id is not None and "cli" in shapes and live_deadline.allow(
        "cli", settings.project_eval_cli_timeout_sec
    ):
        for bin_cmd in cli_cmds:
            argv = cli_argv_from_script(str(bin_cmd or ""))
            if not argv or not cli_argv_allowed(argv):
                continue
            if await is_cancelled(run.id):
                break
            cli = await call_agent(
                device_id,
                "cli_probe",
                {
                    "project_id": str(project.id),
                    "argv": argv,
                    "timeout_sec": settings.project_eval_cli_timeout_sec,
                },
                timeout=float(settings.project_eval_cli_timeout_sec) + 15,
            )
            rpc_hits = _bump_rpc(cli, rpc_hits, live_deadline.skipped, "cli")
            kind = payload_kind(cli)
            if kind == "timeout":
                path = changed[0] if changed else (indexed_paths[0] if indexed_paths else "")
                if path:
                    live_findings.append(cli_timeout_unknown_draft(path))
                continue
            if cli and cli.get("started") and int(cli.get("exit_code") or 0) != 0 and kind != "skipped":
                path = changed[0] if changed else "unknown"
                draft = FindingDraft(
                    title="CLI probe non-zero exit",
                    body="CLI started then exited non-zero.",
                    severity="high",
                    area="live",
                    verdict="fail",
                    candidate_kind="cli_entrypoint",
                    evidence=[EvidenceSpan(path=path, start_line=1, end_line=1, snippet="")],
                    how_to_verify="Run the package CLI locally and confirm the non-zero exit.",
                    stage="live",
                    live_source="cli",
                    signal="oracle",
                )
                kept = cite_or_drop(
                    draft,
                    source_by_path=source_by_path,
                    specialist_verdict="fail",
                    validator_verdict="fail",
                    oracle_fail=True,
                )
                if kept:
                    live_findings.append(kept)
                break

    tests_ran = tests_actually_ran(tests_note)
    mut_need = float(settings.project_eval_mutation_timeout_sec) + 30
    if (
        agent_present
        and device_id is not None
        and run.scope == "my_changes"
        and tests_ran
        and live_deadline.allow("mutation", mut_need)
        and not await is_cancelled(run.id)
    ):
        await _update(session, run, progress={"stage": "mutation", "stages": [
            {"name": "live_http", "status": "done"},
            {"name": "mutation", "status": "running"},
        ]})
        mutants: list[dict[str, Any]] = []
        for path in changed[:12]:
            lang = detect_language(path) or ""
            text = source_by_path.get(path, "")
            if not text or not lang:
                continue
            hunk_bytes = line_ranges_to_bytes(text, hunks_by_path.get(path) or [])
            for spec in plan_mutants(
                path,
                lang,
                text,
                changed_byte_ranges=hunk_bytes or None,
                max_mutants=settings.project_eval_max_mutants,
            ):
                mutants.append(
                    {
                        "id": spec.mutant_id,
                        "path": spec.path,
                        "start_byte": spec.start_byte,
                        "end_byte": spec.end_byte,
                        "replacement": spec.replacement,
                        "operator": spec.operator,
                    }
                )
            if len(mutants) >= settings.project_eval_max_mutants:
                break
        if mutants:
            mut = await call_agent(
                device_id,
                "mutate_changed",
                {
                    "project_id": str(project.id),
                    "mutants": mutants[: settings.project_eval_max_mutants],
                    "timeout_sec": settings.project_eval_mutation_timeout_sec,
                },
                timeout=float(settings.project_eval_mutation_timeout_sec) + 30,
            )
            rpc_hits = _bump_rpc(mut, rpc_hits, live_deadline.skipped, "mutation")
            if mut is not None and mut.get("coverage_unknown") is not None:
                coverage_unknown = bool(mut.get("coverage_unknown"))
            if mut and mut.get("tests_ran") is False:
                survivors = []
            else:
                survivors = (mut or {}).get("survivors") or []
            for row in survivors:
                emd = "abstain"
                if budget.take(1):
                    from app.project_eval.llm import complete_json
                    from app.project_eval.schemas import EMD_JSON_SCHEMA

                    data = await complete_json(
                        "Is this surviving mutant equivalent to the original? "
                        "Answer equivalent yes/no/abstain.\n"
                        f"{row}",
                        schema=EMD_JSON_SCHEMA,
                        operation=uctx.OP_EVAL_MUTANT,
                        budget=budget,
                        user_id=user_id,
                        project_id=project_id,
                        correlation_id=corr,
                        max_tokens=512,
                    )
                    eq = str(data.get("equivalent") or "abstain")
                    emd = "not_equivalent" if eq == "no" else ("equivalent" if eq == "yes" else "abstain")
                path = posix_path(str(row.get("path") or changed[0]))
                line = int(row.get("start_line") or 1)
                draft = FindingDraft(
                    title="Mutation survivor",
                    body="A mutant of the diff survived tests. Equivalent-mutant detection may abstain.",
                    severity="medium",
                    area="mutation",
                    verdict="unknown",
                    candidate_kind="changed_symbol",
                    evidence=[EvidenceSpan(path=path, start_line=line, end_line=line, snippet="")],
                    how_to_verify="Inspect the surviving mutant hunk and add a test that kills it.",
                    stage="mutation",
                )
                kept = cite_or_drop(
                    draft,
                    source_by_path=source_by_path,
                    specialist_verdict="fail",
                    validator_verdict="fail",
                    mutation_survivor=True,
                    emd=emd,
                    start_byte=row.get("start_byte"),
                )
                if kept:
                    live_findings.append(kept)

    live_available = agent_present and rpc_hits > 0
    combined = merge_findings(promoted + live_findings + secret_findings)

    published = (
        await session.execute(
            select(ProjectEvalFinding.fingerprint)
            .join(ProjectEvalRun, ProjectEvalFinding.run_id == ProjectEvalRun.id)
            .where(
                ProjectEvalRun.project_id == run.project_id,
                ProjectEvalRun.published_at.is_not(None),
            )
        )
    ).scalars().all()
    combined = apply_known_open(
        combined,
        published_fingerprints=set(published),
        triage_by_fp=triage_by_fp,
    )

    prev = (
        await session.execute(
            select(ProjectEvalRun)
            .where(
                ProjectEvalRun.created_by == run.created_by,
                ProjectEvalRun.project_id == run.project_id,
                ProjectEvalRun.scope == run.scope,
                ProjectEvalRun.status == "completed",
                ProjectEvalRun.id != run.id,
            )
            .order_by(ProjectEvalRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    prev_fps: set[str] = set()
    if prev is not None:
        rows = (
            await session.execute(
                select(ProjectEvalFinding.fingerprint).where(
                    ProjectEvalFinding.run_id == prev.id,
                    ProjectEvalFinding.verdict == "fail",
                )
            )
        ).scalars().all()
        prev_fps = set(rows)
    combined, resolved = apply_regression(combined, previous_open=prev_fps)

    if prev is not None and perf.get("test_wall_ms") is not None:
        prev_perf = (prev.summary or {}).get("perf") if isinstance(prev.summary, dict) else None
        last_ms = None
        if isinstance(prev_perf, dict):
            last_ms = prev_perf.get("test_wall_ms")
        now_ms = int(perf["test_wall_ms"])
        if last_ms and int(last_ms) > 0:
            perf["last_test_wall_ms"] = int(last_ms)
        if last_ms and int(last_ms) > 0 and now_ms > int(last_ms) * 1.15:
            still_slow = True
            if (
                agent_present
                and device_id is not None
                and live_deadline.allow("tests_perf_repeat", settings.project_eval_test_timeout_sec)
                and not await is_cancelled(run.id)
            ):
                t0 = time.monotonic()
                again = await call_agent(
                    device_id,
                    "run_tests",
                    {
                        "project_id": str(project.id),
                        "collect_only": False,
                        "timeout_sec": settings.project_eval_test_timeout_sec,
                    },
                    timeout=float(settings.project_eval_test_timeout_sec) + 30,
                )
                rpc_hits = _bump_rpc(again, rpc_hits, live_deadline.skipped, "tests_perf_repeat")
                second_ms = int((time.monotonic() - t0) * 1000)
                perf["test_wall_ms_repeat"] = second_ms
                still_slow = second_ms > int(last_ms) * 1.15
            path = changed[0] if changed else (indexed_paths[0] if indexed_paths else "")
            if still_slow and path:
                combined.append(
                    perf_unknown_draft(
                        path,
                        f"Tests took {now_ms}ms vs last eval {int(last_ms)}ms (>15%). No mapped stack, so this is unknown not fail.",
                    )
                )
                combined = merge_findings(combined)

    drift = False
    await session.refresh(project)
    if project.index_generation != snapshot_gen:
        drift = True
    if overlay is not None:
        await session.refresh(overlay)
        if overlay.last_merkle != merkle:
            drift = True

    fail_n = sum(1 for d in combined if d.verdict == "fail")
    unknown_n = sum(1 for d in combined if d.verdict != "fail")
    summary = {
        "counts": {"fail": fail_n, "unknown": unknown_n},
        "coverage_note": "Coverage percent is never a pass.",
        "tests_note": tests_note,
        "live_available": live_available,
        "index_drift": drift,
        "empty_diff": False,
        "unparsed_languages": sorted(set(unparsed)),
        "budget_hit": budget.remaining <= 0 or unevaluated > 0,
        "cached": False,
        "judged_files": localized.judged_files,
        "source_files": localized.source_files,
        "settings_hash": eval_settings_hash(),
        "regression": {"resolved": resolved},
        "llm_calls": budget.used,
        "oracles_skipped": live_deadline.skipped,
        "perf": perf,
        "coverage_unknown": coverage_unknown,
        "candidates_total": len(judged),
        "candidates_sent_to_specialist": candidates_sent_to_specialist,
        "findings_judged": findings_judged,
        "leftover_kinds": leftover_kinds,
    }

    session.add_all(
        [
            ProjectEvalFinding(
                run_id=run.id,
                fingerprint=d.fingerprint or fingerprint(
                    area=d.area,
                    path=d.evidence[0].path if d.evidence else "",
                    symbol_qname=None,
                    candidate_kind=d.candidate_kind,
                    start_byte=None,
                    start_line=d.evidence[0].start_line if d.evidence else 1,
                ),
                area=d.area,
                stage=d.stage or "unknown",
                shape=(run.shapes or ["lib"])[0] if run.shapes else None,
                severity=d.severity,
                verdict=d.verdict,
                candidate_kind=d.candidate_kind,
                title=d.title[:200],
                body=d.body,
                evidence=[e.model_dump() for e in d.evidence],
                how_to_verify=d.how_to_verify,
                live_source=d.live_source,
                regression=d.regression,
                signal=d.signal if d.verdict == "fail" else None,
            )
            for d in combined
            if d.evidence
        ]
    )
    await _update(
        session,
        run,
        status="completed",
        summary=summary,
        shapes=shapes,
        changed_paths=run.changed_paths,
        progress={"stage": "done", "stages": [
            {"name": "diff", "status": "done"},
            {"name": "live_tests", "status": "done"},
            {"name": "candidates", "status": "done"},
            {"name": "specialists", "status": "done"},
            {"name": "live_http", "status": "done" if live_available else "skipped"},
            {"name": "mutation", "status": "done"},
        ]},
    )
    await _clear_locks(run)
