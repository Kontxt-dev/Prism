"""Symbol-level code lookups and ticket formatting for the Claude Code MCP bridge.

Pure functions over an IntelligenceRepository-shaped object so they can be
unit-tested with a fake. The local MCP server (agent asset prism_mcp.py) reads
symbol bodies from the user's disk; this side only answers *where* things are,
which the index knows better than grep does.

``project_ids`` is ordered most-specific first (active overlay, then the base
project), matching how the MCP ``fetch`` tool resolves symbols.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.intelligence.path_normalize import normalize_repo_relative_path

_SYMBOL_FIELDS = ("name", "qualified_name", "kind", "file_path", "start_line", "end_line", "signature")


class _Repo(Protocol):
    def list_symbols_in_file(self, project_id: str, file_path: str, *, kinds: list[str] | None = None, limit: int = 40) -> list[dict[str, Any]]: ...
    def search_exact_identifiers(self, project_id: str, identifiers: list[str], *, limit: int = 20) -> list[dict[str, Any]]: ...
    def get_symbol_context(self, project_id: str, symbol_id_value: str, hops: int = 2) -> dict[str, Any]: ...
    def list_test_symbols_for(self, project_id: str, symbol_id_value: str) -> list[dict[str, Any]]: ...


def _trim(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: row.get(k) for k in _SYMBOL_FIELDS}
    doc = (row.get("docstring") or "").strip()
    if doc:
        out["doc"] = doc.splitlines()[0][:160]
    return out


def file_outline(
    repo: _Repo, project_ids: list[str], file_path: str, *, project_root_name: str | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    """Symbols defined in one file, in source order, no bodies."""
    for pid in project_ids:
        for candidate in normalize_repo_relative_path(file_path, project_root_name=project_root_name):
            rows = repo.list_symbols_in_file(pid, candidate, limit=limit)
            if rows:
                return [_trim(r) for r in rows]
    return []


def find_symbols(
    repo: _Repo,
    project_ids: list[str],
    name: str,
    *,
    file_path: str | None = None,
    project_root_name: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Exact name / qualified-name matches, optionally narrowed to one file."""
    wanted_paths = set(normalize_repo_relative_path(file_path, project_root_name=project_root_name)) if file_path else None
    for pid in project_ids:
        rows = repo.search_exact_identifiers(pid, [name], limit=limit * 4 if wanted_paths else limit)
        if wanted_paths:
            rows = [r for r in rows if r.get("file_path") in wanted_paths]
        if rows:
            out = []
            for r in rows[:limit]:
                item = _trim(r)
                item["symbol_id"] = r.get("symbol_id")
                item["project_id"] = pid
                out.append(item)
            return out
    return []


def symbol_references(
    repo: _Repo,
    project_ids: list[str],
    name: str,
    *,
    file_path: str | None = None,
    project_root_name: str | None = None,
) -> dict[str, Any]:
    """Callers, callees and covering tests of one symbol, from the call graph."""
    matches = find_symbols(repo, project_ids, name, file_path=file_path, project_root_name=project_root_name, limit=5)
    if not matches:
        return {"symbol": None, "ambiguous": [], "callers": [], "callees": [], "tests": []}
    target = matches[0]
    ctx = repo.get_symbol_context(target["project_id"], target["symbol_id"], hops=1)
    return {
        "symbol": {k: target[k] for k in _SYMBOL_FIELDS},
        # Other symbols with the same name — the caller may have meant one of these.
        "ambiguous": [{k: m[k] for k in ("qualified_name", "file_path", "start_line")} for m in matches[1:]],
        "callers": [_trim(r) for r in ctx.get("callers") or []],
        "callees": [_trim(r) for r in ctx.get("callees") or []],
        "tests": [_trim(r) for r in repo.list_test_symbols_for(target["project_id"], target["symbol_id"])],
    }


def _section(title: str, items: list[Any], limit: int) -> list[str]:
    items = [str(i).strip() for i in items if i and str(i).strip()]
    if not items:
        return []
    lines = [f"{title}:"] + [f"- {i[:300]}" for i in items[:limit]]
    if len(items) > limit:
        lines.append(f"- …{len(items) - limit} more")
    return lines


def format_ticket(snapshot: dict[str, Any], *, max_chars: int = 2500) -> str:
    """Render a JiraLiveSnapshotService snapshot as compact markdown for an agent.

    Order is by how much each part constrains a code change: what to build,
    what not to break, then where it probably lives.
    """
    wc = snapshot.get("work_context") or {}
    key = snapshot.get("work_key") or "?"
    head = f"# {key}: {wc.get('title') or 'Untitled'}"
    if wc.get("status"):
        head += f" ({wc['status']})"
    lines = [head]
    if wc.get("external_url"):
        lines.append(wc["external_url"])
    body = (wc.get("body_raw") or "").strip()
    if body:
        lines += ["", body[:800] + ("…" if len(body) > 800 else "")]

    scope = wc.get("scope_boundaries") or {}
    out_of_scope = scope.get("out") if isinstance(scope, dict) else None
    for title, items, limit in (
        ("Requirements", wc.get("requirements") or [], 8),
        ("Constraints", wc.get("constraints") or [], 5),
        ("Decisions", wc.get("decisions") or [], 5),
        ("Out of scope", out_of_scope or [], 5),
        ("Open questions", wc.get("open_questions") or [], 3),
        ("Epic", wc.get("epic_titles") or [], 2),
    ):
        section = _section(title, items, limit)
        if section:
            lines += [""] + section

    targets = [t.get("file_path") for t in snapshot.get("code_targets") or [] if t.get("file_path")]
    targets = list(dict.fromkeys(targets))
    if targets:
        lines += ["", "Likely code (from Prism's index, verify before editing):"] + [f"- {p}" for p in targets[:6]]
    elif snapshot.get("code_targets_pending"):
        lines += ["", "Likely code: still being located (ask again in a few seconds, or search for it)."]

    text = "\n".join(lines)
    if len(text) > max_chars:
        # Cut on a line boundary so the agent never sees half a requirement.
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n…(truncated)"
    return text
