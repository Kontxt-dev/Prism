"""Agentless-style hierarchical localization. Code-orchestrated, not a swarm."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.intelligence.question_hops import (
    alias_stem,
    extract_import_specs,
    is_skip_hop_path,
    match_stem_paths,
    resolve_relative_candidates,
)
from app.project_eval.diff import norm_edge_type
from app.project_eval.paths import has_vendor_component, posix_path
from app.project_eval.schemas import Candidate
from app.project_eval.sources import window_lines


def hop_neighbor_paths(
    seed_paths: list[str],
    source_by_path: dict[str, str],
    indexed_paths: list[str],
    *,
    cap: int = 30,
) -> list[str]:
    """1-hop import neighbors via question_hops parsers — not path regex."""
    indexed = {posix_path(p) for p in indexed_paths if p}
    extra: list[str] = []
    seen = {posix_path(p) for p in seed_paths}
    for path in seed_paths:
        body = source_by_path.get(posix_path(path), "")
        if not body:
            continue
        for spec, _names, _rel in extract_import_specs(body)[:8]:
            rel_spec = spec
            if spec.startswith(".") and not spec.startswith("./") and not spec.startswith("../"):
                if spec.startswith(".."):
                    rel_spec = "../" + spec[2:].lstrip(".")
                else:
                    rel_spec = "./" + spec[1:]
            for cand in resolve_relative_candidates(path, rel_spec):
                p = posix_path(cand)
                if p in indexed and p not in seen and not is_skip_hop_path(p):
                    seen.add(p)
                    extra.append(p)
                    if len(extra) >= cap:
                        return extra
            stem = alias_stem(spec)
            if not stem:
                continue
            for hit in match_stem_paths(list(indexed), stem)[:2]:
                p = posix_path(hit)
                if p not in seen and not is_skip_hop_path(p):
                    seen.add(p)
                    extra.append(p)
                    if len(extra) >= cap:
                        return extra
    return extra


@dataclass
class LocalizedFile:
    path: str
    skeleton: list[str] = field(default_factory=list)
    full_symbols: list[str] = field(default_factory=list)
    body_windows: dict[str, str] = field(default_factory=dict)


@dataclass
class LocalizedSet:
    files: list[LocalizedFile]
    candidates: list[Candidate]
    judged_files: int
    source_files: int
    source_by_path: dict[str, str] = field(default_factory=dict)
    hunks_by_path: dict[str, list[tuple[int, int]]] = field(default_factory=dict)


def _looks_like_test_path(path: str) -> bool:
    base = posix_path(path).rsplit("/", 1)[-1].lower()
    low = f"/{posix_path(path).lower()}/"
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or base.endswith("_test.go")
        or base.endswith("_test.rs")
        or ".test." in base
        or ".spec." in base
        or "/tests/" in low
        or "/__tests__/" in low
    )


def rank_entire_project_paths(
    *,
    file_paths: list[str],
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    insights: dict[str, Any] | None,
    cap: int,
) -> list[str]:
    """Rank entire-project files: insights, missing TESTS, import fan-in. Cap judged set."""
    scores: dict[str, int] = {}
    for path in file_paths:
        p = posix_path(path)
        if p and not has_vendor_component(p):
            scores[p] = 0

    def bump(path: str, n: int) -> None:
        p = posix_path(path)
        if not p or has_vendor_component(p):
            return
        scores[p] = scores.get(p, 0) + n

    blob = insights or {}
    for row in blob.get("god_nodes") or []:
        if isinstance(row, dict):
            bump(str(row.get("file_path") or ""), 100)
    for row in blob.get("surprising_connections") or []:
        if isinstance(row, dict):
            bump(str(row.get("file_path") or row.get("from_path") or ""), 80)

    by_id = {str(row.get("symbol_id")): row for row in symbols}
    tested: set[str] = set()
    fan_in: dict[str, int] = {}
    for edge in edges:
        et = norm_edge_type(edge.get("edge_type"))
        if et == "TESTS":
            tested.add(str(edge.get("to_symbol_id") or ""))
        if et == "IMPORTS":
            dst = str(edge.get("to_symbol_id") or "")
            row = by_id.get(dst)
            if not row:
                continue
            path = posix_path(str(row.get("file_path") or ""))
            if path:
                fan_in[path] = fan_in.get(path, 0) + 1
    for path, n in fan_in.items():
        bump(path, min(n, 30))
    for row in symbols:
        kind = str(row.get("kind") or "")
        if kind not in {"function", "method"}:
            continue
        sid = str(row.get("symbol_id") or "")
        path = posix_path(str(row.get("file_path") or ""))
        if not path or sid in tested or _looks_like_test_path(path):
            continue
        bump(path, 15)

    ranked = sorted(scores.keys(), key=lambda p: (-scores[p], p))
    return [p for p in ranked if p][: max(1, cap)]


def missing_tests_candidates(
    symbols: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    paths: set[str],
    cap: int = 30,
) -> list[Candidate]:
    tested = {
        str(edge.get("to_symbol_id") or "")
        for edge in edges
        if norm_edge_type(edge.get("edge_type")) == "TESTS"
    }
    allowed = {posix_path(p) for p in paths}
    out: list[Candidate] = []
    for row in symbols:
        if str(row.get("kind") or "") not in {"function", "method"}:
            continue
        sid = str(row.get("symbol_id") or "")
        if sid in tested:
            continue
        path = posix_path(str(row.get("file_path") or ""))
        if not path or path not in allowed or _looks_like_test_path(path):
            continue
        start = int(row.get("start_line") or 1)
        end = int(row.get("end_line") or start)
        out.append(
            Candidate(
                kind="surprising_edge",
                path=path,
                start_line=start,
                end_line=end,
                symbol_qname=str(row.get("qualified_name") or "") or None,
                extra={"missing_tests": True},
            )
        )
        if len(out) >= cap:
            break
    return out


def _symbol_in_hunk(sym: dict[str, Any], hunks: list[tuple[int, int]]) -> bool:
    start = int(sym.get("start_line") or 0)
    end = int(sym.get("end_line") or start)
    for hs, he in hunks:
        if end >= hs and start <= he:
            return True
    return False


def localize(
    *,
    file_paths: list[str],
    symbols: list[dict[str, Any]],
    candidates: list[Candidate],
    source_by_path: dict[str, str],
    max_suspects: int,
    change_summary: str = "",
    search_hits: list[dict[str, Any]] | None = None,
    hunks_by_path: dict[str, list[tuple[int, int]]] | None = None,
    source_file_count: int | None = None,
) -> LocalizedSet:
    """File list → skeleton (signatures) → full bodies only for selected symbols."""
    ranked_paths: list[str] = []
    seen: set[str] = set()

    def _add(path: str) -> None:
        p = posix_path(path)
        if not p or p in seen:
            return
        seen.add(p)
        ranked_paths.append(p)

    for hit in search_hits or []:
        _add(str(hit.get("path") or hit.get("file_path") or ""))
    for cand in candidates:
        if cand.kind in {"changed_symbol", "diff_hunk", "stack_frame", "error_handler"}:
            _add(cand.path)
    for cand in candidates:
        _add(cand.path)
    for path in file_paths:
        _add(path)

    symbols_by_path: dict[str, list[dict[str, Any]]] = {}
    for row in symbols:
        symbols_by_path.setdefault(posix_path(str(row.get("file_path") or "")), []).append(row)

    selected = ranked_paths[: max(1, max_suspects)]
    files: list[LocalizedFile] = []
    hunks_by_path = hunks_by_path or {}

    for path in selected:
        rows = symbols_by_path.get(path) or []
        skeleton = [
            str(row.get("signature") or row.get("qualified_name") or row.get("name") or "")
            for row in rows
            if row.get("kind") != "module"
        ]
        full: list[str] = []
        bodies: dict[str, str] = {}
        source = source_by_path.get(path, "")
        hunks = hunks_by_path.get(path) or []
        cand_qnames = {
            c.symbol_qname
            for c in candidates
            if c.path == path and c.symbol_qname
        }
        for row in rows:
            qname = str(row.get("qualified_name") or "")
            if not qname:
                continue
            take = qname in cand_qnames or (hunks and _symbol_in_hunk(row, hunks))
            if not take:
                continue
            full.append(qname)
            start = int(row.get("start_line") or 1)
            end = int(row.get("end_line") or start)
            bodies[qname] = window_lines(source, start, end)
        files.append(
            LocalizedFile(
                path=path,
                skeleton=skeleton,
                full_symbols=full,
                body_windows=bodies,
            )
        )

    kept_cands = [c for c in candidates if c.path in set(selected)]
    selected_set = set(selected)
    return LocalizedSet(
        files=files,
        candidates=kept_cands,
        judged_files=len(selected),
        source_files=source_file_count if source_file_count is not None else len(file_paths),
        source_by_path={p: source_by_path.get(p, "") for p in selected_set},
        hunks_by_path={p: (hunks_by_path or {}).get(p) or [] for p in selected_set},
    )


def pack_candidate_context(
    candidate: Candidate,
    localized: LocalizedSet,
    *,
    neighbor_snippets: list[str] | None = None,
    diff_hunk: str | None = None,
) -> str:
    loc = next((f for f in localized.files if f.path == candidate.path), None)
    parts = [
        f"path: {candidate.path}",
        f"kind: {candidate.kind}",
        f"lines: {candidate.start_line}-{candidate.end_line}",
    ]
    source = localized.source_by_path.get(candidate.path, "")
    window = window_lines(source, candidate.start_line, candidate.end_line) if source else ""
    if window.strip():
        parts.append("window:\n" + window)
    if candidate.symbol_qname:
        parts.append(f"symbol: {candidate.symbol_qname}")
        if loc and candidate.symbol_qname in loc.body_windows:
            body = loc.body_windows[candidate.symbol_qname]
            if body.strip() and body.strip() != window.strip():
                parts.append("body:\n" + body)
        elif loc and loc.skeleton:
            parts.append("skeleton:\n" + "\n".join(loc.skeleton[:40]))
    hunk_text = diff_hunk
    if hunk_text is None:
        ranges = localized.hunks_by_path.get(candidate.path) or []
        if ranges:
            hunk_text = ", ".join(f"L{a}-L{b}" for a, b in ranges[:8])
    if hunk_text:
        parts.append("diff_hunk:\n" + hunk_text)
    snippets = neighbor_snippets
    if snippets is None:
        snippets = []
        for other in localized.files:
            if other.path == candidate.path:
                continue
            if other.body_windows:
                qname, text = next(iter(other.body_windows.items()))
                snippets.append(f"{other.path} {qname}:\n{text[:800]}")
            elif other.skeleton:
                snippets.append(f"{other.path}:\n" + "\n".join(other.skeleton[:8]))
            if len(snippets) >= 3:
                break
    if snippets:
        parts.append("neighbors:\n" + "\n---\n".join(snippets[:3]))
    return "\n".join(parts)
