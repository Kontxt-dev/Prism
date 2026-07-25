"""Definition following: pull callee / constant definitions for top hits."""

from __future__ import annotations

import re
from typing import Any, Protocol


_IDENT = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\b")
_STOP = frozenset(
    {
        "return",
        "const",
        "true",
        "false",
        "none",
        "null",
        "self",
        "this",
        "await",
        "async",
        "function",
        "class",
        "import",
        "from",
        "def",
        "var",
        "let",
        "print",
        "console",
        "error",
        "assert",
        "throw",
        "new",
        "typeof",
        "undefined",
    }
)


class _Repo(Protocol):
    def list_neighbor_symbols(
        self, project_id: str, symbol_ids: list[str], *, limit_per: int = 8
    ) -> dict[str, list[dict[str, Any]]]: ...

    def search_exact_identifiers(
        self, project_id: str, identifiers: list[str], *, limit: int = 20
    ) -> list[dict[str, Any]]: ...

    def get_symbol(self, project_id: str, symbol_id: str) -> dict[str, Any] | None: ...

    def list_symbols_in_file(
        self, project_id: str, file_path: str, *, kinds: list[str] | None = None
    ) -> list[dict[str, Any]]: ...


def _unresolved_idents(hit: dict[str, Any]) -> list[str]:
    text = " ".join(
        str(hit.get(k) or "")
        for k in ("chunk_text", "body_snippet", "signature", "summary")
    )
    found: list[str] = []
    seen: set[str] = set()
    for tok in _IDENT.findall(text):
        if tok.lower() in _STOP:
            continue
        if tok[0].islower() and "_" not in tok and tok != tok.upper():
            # Keep camelCase and snake_case / CONST
            if not any(c.isupper() for c in tok[1:]):
                continue
        key = tok.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(tok)
        if len(found) >= 8:
            break
    return found


def follow_definitions(
    repo: Any,
    project_id: str,
    hits: list[dict[str, Any]],
    *,
    budget: int = 8,
    per_seed: int = 3,
) -> list[dict[str, Any]]:
    """
    For top hits, follow call/use neighbors, unresolved identifiers, and
    same-file constants. Returns definition hits tagged with match_channels.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    seed_ids = [h.get("symbol_id") for h in hits[:12] if h.get("symbol_id")]
    for h in hits[:12]:
        sid = h.get("symbol_id")
        if sid:
            seen.add(str(sid))

    neighbor_map: dict[str, list[dict[str, Any]]] = {}
    if seed_ids and hasattr(repo, "list_neighbor_symbols"):
        try:
            neighbor_map = repo.list_neighbor_symbols(project_id, seed_ids, limit_per=per_seed)
        except TypeError:
            neighbor_map = repo.list_neighbor_symbols(project_id, seed_ids)

    def _add(row: dict[str, Any], *, reason: str) -> None:
        nonlocal out
        if len(out) >= budget:
            return
        key = str(row.get("symbol_id") or row.get("hit_id") or row.get("chunk_id") or "")
        if not key or key in seen:
            return
        seen.add(key)
        hit = dict(row)
        channels = set(hit.get("match_channels") or [])
        channels.add("definition")
        channels.add(reason)
        hit["match_channels"] = sorted(channels)
        hit["definition_reason"] = reason
        # Mild score so they pack but don't dominate primary ranking.
        hit["score"] = max(float(hit.get("score") or 0.0), 0.35)
        out.append(hit)

    # 1) Graph neighbors (calls/uses preferred when edge_type present).
    for seed in hits[:8]:
        sid = seed.get("symbol_id")
        if not sid:
            continue
        added = 0
        for nbr in neighbor_map.get(sid, []):
            edge = (nbr.get("edge_type") or nbr.get("relation") or "").lower()
            if edge and edge not in {"calls", "uses", "imports", "contains", ""}:
                continue
            _add(nbr, reason="graph_def")
            added += 1
            if added >= per_seed or len(out) >= budget:
                break
        if len(out) >= budget:
            return out

    # 2) Same-file constants for selected implementation files.
    for seed in hits[:8]:
        path = seed.get("file_path")
        if not path:
            continue
        if hasattr(repo, "list_symbols_in_file"):
            try:
                same = repo.list_symbols_in_file(
                    project_id, path, kinds=["constant", "variable"]
                )
            except TypeError:
                same = [
                    s
                    for s in repo.list_symbols_in_file(project_id, path)
                    if (s.get("kind") or "").lower() in {"constant", "variable"}
                ]
        else:
            same = []
        for sym in same[:per_seed]:
            _add(sym, reason="same_file_constant")
            if len(out) >= budget:
                return out

    # 3) Unresolved identifier exact lookup.
    for seed in hits[:6]:
        idents = _unresolved_idents(seed)
        if not idents or not hasattr(repo, "search_exact_identifiers"):
            continue
        found = repo.search_exact_identifiers(project_id, idents, limit=per_seed)
        for row in found:
            kind = (row.get("kind") or "").lower()
            # Prefer definitions / constants over more tests.
            path = (row.get("file_path") or "").lower()
            if "/test" in path and kind not in {"constant"}:
                continue
            _add(row, reason="ident_resolve")
            if len(out) >= budget:
                return out

    return out
