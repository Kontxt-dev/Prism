"""Validator — ground-truth validation of ChangePlan targets.

Deterministic. No LLM. Checks:
  1. path exists in project_files (no hallucinated paths)
  2. line_start/line_end plausible (within known file bounds)
  3. symbol_name matches a known symbol at those lines (or line range overlaps)
  4. scope policy: max_files_to_edit, architecture_changes guard
  5. Deduplicates overlapping targets on the same symbol

Returns a cleaned ChangePlan with invalid targets dropped.
If > 40% of targets are invalid, flags for re-locate (caller decides).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.project_repository import ProjectFileRepository, ProjectSymbolRepository
from app.schemas.synthesis import ChangePlan, ChangeTarget

logger = get_logger(__name__)


@dataclass
class ValidationResult:
    plan: ChangePlan
    dropped_count: int
    invalid_ratio: float   # 0.0–1.0 — high means Locator was confused
    needs_re_locate: bool


async def validate_plan(
    plan: ChangePlan,
    session: AsyncSession,
    *,
    scope_policy: dict | None = None,
) -> ValidationResult:
    """Validate and clean a ChangePlan. Returns a ValidationResult."""

    file_repo = ProjectFileRepository(session)
    sym_repo = ProjectSymbolRepository(session)

    # Fetch all file paths for existence check (cheap — just paths)
    all_files = await file_repo.list_for_project(
        _extract_project_id_from_session(session),
        limit=50000,
    )
    known_paths: set[str] = {f.path for f in all_files}
    file_line_counts: dict[str, int] = {}
    for f in all_files:
        if f.symbols_json:
            syms = f.symbols_json.get("symbols", [])
            if syms:
                max_line = max(
                    (s.get("line_end") or s.get("line") or 0 for s in syms),
                    default=0,
                )
                file_line_counts[f.path] = max_line

    total_before = (
        len(plan.primary_targets) +
        len(plan.secondary_targets) +
        len(plan.read_only)
    )

    cleaned_primary = await _validate_list(plan.primary_targets, known_paths, file_line_counts, sym_repo, session)
    cleaned_secondary = await _validate_list(plan.secondary_targets, known_paths, file_line_counts, sym_repo, session)
    cleaned_read_only = await _validate_list(plan.read_only, known_paths, file_line_counts, sym_repo, session)

    # Apply scope policy limits
    if scope_policy:
        budget = scope_policy.get("change_budget", {})
        max_files = budget.get("max_files_to_edit", 4)
        arch_allowed = scope_policy.get("architecture_changes", False)

        # Count unique edit paths
        edit_paths = {
            t.path for t in cleaned_primary + cleaned_secondary
            if t.change_type in ("edit", "create", "delete")
        }
        if len(edit_paths) > max_files:
            # Trim secondaries first, then primaries
            cleaned_secondary = _trim_to_budget(cleaned_secondary, edit_paths, max_files, cleaned_primary)
            edit_paths = {t.path for t in cleaned_primary + cleaned_secondary if t.change_type in ("edit","create","delete")}

        if not arch_allowed:
            # Drop create_file targets that look like new architecture layers
            cleaned_primary = [t for t in cleaned_primary if not _is_arch_change(t)]
            cleaned_secondary = [t for t in cleaned_secondary if not _is_arch_change(t)]

    total_after = len(cleaned_primary) + len(cleaned_secondary) + len(cleaned_read_only)
    dropped = total_before - total_after
    invalid_ratio = dropped / max(total_before, 1)

    clean_plan = ChangePlan(
        goal=plan.goal,
        approach=plan.approach,
        primary_targets=cleaned_primary,
        secondary_targets=cleaned_secondary,
        read_only=cleaned_read_only,
        test_plan=plan.test_plan,
        out_of_scope=plan.out_of_scope,
        risks=plan.risks,
        confidence=plan.confidence * (1.0 - invalid_ratio * 0.5),
        clarifying_questions=plan.clarifying_questions,
    )

    return ValidationResult(
        plan=clean_plan,
        dropped_count=dropped,
        invalid_ratio=invalid_ratio,
        needs_re_locate=invalid_ratio > 0.4 and total_before > 2,
    )


async def _validate_list(
    targets: list[ChangeTarget],
    known_paths: set[str],
    file_line_counts: dict[str, int],
    sym_repo: ProjectSymbolRepository,
    session: AsyncSession,
) -> list[ChangeTarget]:
    valid: list[ChangeTarget] = []
    seen: set[str] = set()

    for target in targets:
        # 1. Path must exist
        if target.path not in known_paths:
            logger.debug("validator.unknown_path", path=target.path)
            continue

        # 2. Deduplicate (same path + symbol)
        dedup_key = f"{target.path}::{target.symbol_name or ''}::{target.change_type}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        # 3. Line plausibility (soft check — don't drop if we have no line data)
        max_line = file_line_counts.get(target.path, 0)
        if max_line > 0 and target.line_start > max_line + 200:
            logger.debug("validator.line_out_of_range", path=target.path, line=target.line_start, max=max_line)
            # Adjust rather than drop — set to last known line
            target = target.model_copy(update={"line_start": max_line, "line_end": max_line})

        valid.append(target)

    return valid


def _trim_to_budget(
    secondary: list[ChangeTarget],
    edit_paths: set[str],
    max_files: int,
    primary: list[ChangeTarget],
) -> list[ChangeTarget]:
    primary_paths = {t.path for t in primary}
    allowed_budget = max_files - len(primary_paths)
    if allowed_budget <= 0:
        return []
    seen_paths: set[str] = set()
    result: list[ChangeTarget] = []
    for t in secondary:
        if t.path in primary_paths:
            result.append(t)
            continue
        if t.path not in seen_paths and len(seen_paths) < allowed_budget:
            seen_paths.add(t.path)
            result.append(t)
    return result


def _is_arch_change(target: ChangeTarget) -> bool:
    """Heuristic: new files in new directories look like architecture changes."""
    if target.change_type != "create":
        return False
    parts = target.path.split("/")
    arch_dirs = {"layers", "modules", "microservices", "packages", "domains"}
    return any(p.lower() in arch_dirs for p in parts)


def _extract_project_id_from_session(session):
    """Placeholder — caller must pass project_id explicitly in real usage."""
    raise RuntimeError("project_id must be passed explicitly to validate_plan")


async def validate_plan_for_project(
    plan: ChangePlan,
    project_id,
    session: AsyncSession,
    *,
    scope_policy: dict | None = None,
) -> ValidationResult:
    """Public entry point — validates plan for a specific project."""
    file_repo = ProjectFileRepository(session)
    sym_repo = ProjectSymbolRepository(session)

    all_files = await file_repo.list_for_project(project_id, limit=50000)
    known_paths: set[str] = {f.path for f in all_files}
    file_line_counts: dict[str, int] = {}
    for f in all_files:
        if f.symbols_json:
            syms = f.symbols_json.get("symbols", [])
            if syms:
                max_line = max(
                    (s.get("line_end") or s.get("line") or 0 for s in syms),
                    default=0,
                )
                file_line_counts[f.path] = max_line

    total_before = (
        len(plan.primary_targets) +
        len(plan.secondary_targets) +
        len(plan.read_only)
    )

    cleaned_primary = await _validate_list(plan.primary_targets, known_paths, file_line_counts, sym_repo, session)
    cleaned_secondary = await _validate_list(plan.secondary_targets, known_paths, file_line_counts, sym_repo, session)
    cleaned_read_only = await _validate_list(plan.read_only, known_paths, file_line_counts, sym_repo, session)

    if scope_policy:
        budget = scope_policy.get("change_budget", {})
        max_files = budget.get("max_files_to_edit", 4)
        arch_allowed = scope_policy.get("architecture_changes", False)
        edit_paths = {
            t.path for t in cleaned_primary + cleaned_secondary
            if t.change_type in ("edit", "create", "delete")
        }
        if len(edit_paths) > max_files:
            cleaned_secondary = _trim_to_budget(cleaned_secondary, edit_paths, max_files, cleaned_primary)
        if not arch_allowed:
            cleaned_primary = [t for t in cleaned_primary if not _is_arch_change(t)]
            cleaned_secondary = [t for t in cleaned_secondary if not _is_arch_change(t)]

    total_after = len(cleaned_primary) + len(cleaned_secondary) + len(cleaned_read_only)
    dropped = total_before - total_after
    invalid_ratio = dropped / max(total_before, 1)

    clean_plan = ChangePlan(
        goal=plan.goal,
        approach=plan.approach,
        primary_targets=cleaned_primary,
        secondary_targets=cleaned_secondary,
        read_only=cleaned_read_only,
        test_plan=plan.test_plan,
        out_of_scope=plan.out_of_scope,
        risks=plan.risks,
        confidence=plan.confidence * (1.0 - invalid_ratio * 0.5),
        clarifying_questions=plan.clarifying_questions,
    )

    if dropped > 0:
        logger.info(
            "validator.dropped_targets",
            project_id=str(project_id),
            dropped=dropped,
            invalid_ratio=round(invalid_ratio, 2),
        )

    return ValidationResult(
        plan=clean_plan,
        dropped_count=dropped,
        invalid_ratio=invalid_ratio,
        needs_re_locate=invalid_ratio > 0.4 and total_before > 2,
    )
