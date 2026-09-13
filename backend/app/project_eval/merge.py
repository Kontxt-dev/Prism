"""Fingerprint merge, known_open, regression vs previous run."""

from __future__ import annotations

from typing import Any

from app.project_eval.schemas import FindingDraft
from app.project_eval.verify import stamp_fingerprint


def eval_cache_eligible(*, scope: str, overlay_id: object | None) -> bool:
    """Working-tree my_changes can move without an index bump — never cache that."""
    if scope == "entire_project":
        return True
    return overlay_id is not None


def merge_findings(drafts: list[FindingDraft]) -> list[FindingDraft]:
    by_fp: dict[str, FindingDraft] = {}
    order: list[str] = []
    for draft in drafts:
        if not draft.fingerprint:
            stamp_fingerprint(draft)
        fp = draft.fingerprint
        if not fp:
            continue
        if fp not in by_fp:
            by_fp[fp] = draft
            order.append(fp)
            continue
        existing = by_fp[fp]
        if existing.verdict != "fail" and draft.verdict == "fail":
            by_fp[fp] = draft
        elif existing.verdict == draft.verdict and (draft.signal and not existing.signal):
            by_fp[fp] = draft
    return [by_fp[fp] for fp in order]


def apply_known_open(
    drafts: list[FindingDraft],
    *,
    published_fingerprints: set[str],
    triage_by_fp: dict[str, str],
) -> list[FindingDraft]:
    kept: list[FindingDraft] = []
    for draft in drafts:
        fp = draft.fingerprint or ""
        status = triage_by_fp.get(fp)
        if status in {"false_positive", "wontfix"}:
            continue
        if fp in published_fingerprints and status not in {"false_positive", "wontfix"}:
            draft.regression = "known_open"
        kept.append(draft)
    return kept


def apply_regression(
    drafts: list[FindingDraft],
    *,
    previous_open: set[str],
) -> tuple[list[FindingDraft], list[str]]:
    current = {d.fingerprint for d in drafts if d.fingerprint}
    resolved = sorted(previous_open - current)
    for draft in drafts:
        fp = draft.fingerprint or ""
        if draft.regression == "known_open":
            continue
        if fp in previous_open:
            draft.regression = "still_open"
        else:
            draft.regression = "new"
    return drafts, resolved


def cache_key_matches(
    *,
    index_generation: int | None,
    overlay_merkle: str | None,
    changed_paths: list[str] | None,
    settings_hash: str | None,
    other: dict[str, Any],
    base_ref: str | None = None,
    path_prefixes: list[str] | None = None,
) -> bool:
    if int(other.get("index_generation") or 0) != int(index_generation or 0):
        return False
    if (other.get("overlay_merkle") or None) != (overlay_merkle or None):
        return False
    if (other.get("base_ref") or None) != (base_ref or None):
        return False
    prev_prefixes = [str(p) for p in (other.get("path_prefixes") or [])]
    now_prefixes = [str(p) for p in (path_prefixes or [])]
    if sorted(prev_prefixes) != sorted(now_prefixes):
        return False
    if changed_paths is not None:
        prev_paths = [str(p) for p in (other.get("changed_paths") or [])]
        now_paths = [str(p) for p in changed_paths]
        if sorted(prev_paths) != sorted(now_paths):
            return False
    prev_hash = None
    summary = other.get("summary") or {}
    if isinstance(summary, dict):
        prev_hash = summary.get("settings_hash")
    return prev_hash == settings_hash
