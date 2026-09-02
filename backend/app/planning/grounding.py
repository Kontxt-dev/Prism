"""Precision-tier grounding: resolve request tokens against THIS index.

No per-repo filename catalogs. Tests run against an indexed path set without SQLite.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.planning.ledger import PlanningLedger

_STOP = frozenset(
    {
        "add",
        "create",
        "implement",
        "build",
        "the",
        "a",
        "an",
        "for",
        "when",
        "with",
        "new",
        "and",
        "to",
        "of",
        "in",
        "on",
        "do",
        "not",
        "dont",
        "don't",
        "every",
        "prefer",
        "extending",
        "extend",
        "existing",
        "into",
        "from",
        "this",
        "that",
        "should",
        "using",
        "use",
        "into",
        "over",
        "than",
        "each",
        "all",
        "any",
        "our",
        "your",
        "please",
        "also",
        "only",
        "without",
        "across",
        "both",
        "via",
        "into",
        "as",
        "or",
        "be",
        "is",
        "are",
        "it",
        "its",
        "by",
        "at",
        "if",
        "no",
        "yes",
    }
)

# High-document-frequency tokens: never a sole promotion reason.
_HIGH_DF = frozenset(
    {
        "app",
        "user",
        "team",
        "data",
        "api",
        "file",
        "page",
        "src",
        "lib",
        "pkg",
        "mod",
        "core",
        "main",
        "index",
        "common",
        "util",
        "utils",
        "types",
        "const",
        "constants",
        "config",
        "test",
        "tests",
        "hook",
        "hooks",
        "component",
        "components",
        "internal",
        "public",
        "private",
        "base",
        "shared",
        "client",
        "server",
        "http",
        "web",
        "ui",
        "view",
        "model",
        "service",
        "store",
        "handler",
        "controller",
        "route",
        "routes",
        "worker",
        "job",
        "task",
    }
)

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[0-9]+")
_QUOTED_RE = re.compile(r"[`'\"“”]([^`'\"“”]+)[`'\"“”]")
_TIER1_CAP = 5
_IDF_FLOOR = 1.5


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip().lstrip("./")


def file_stem(path: str) -> str:
    return Path(_norm(path)).stem


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def index_suffixes(indexed: set[str]) -> set[str]:
    return {Path(p).suffix.lower() for p in indexed if Path(p).suffix}


def split_ident(token: str) -> list[str]:
    """Keep the original token plus camelCase and snake pieces."""
    raw = (token or "").strip()
    if not raw:
        return []
    out: list[str] = [raw]
    for part in raw.split("_"):
        for piece in part.split("-"):
            if piece and piece not in out:
                out.append(piece)
            for camel in _CAMEL_RE.findall(piece):
                if camel and camel not in out:
                    out.append(camel)
    return out


def distinctive_tokens(request: str) -> list[str]:
    """Original identifier tokens, ranking-stop filtered, original order."""
    seen: set[str] = set()
    out: list[str] = []
    for ident in _IDENT_RE.findall(request or ""):
        low = ident.lower()
        if low in _STOP or len(ident) < 3:
            continue
        if low not in seen:
            seen.add(low)
            out.append(ident)
    return out


def is_high_df_token(token: str) -> bool:
    return compact(token) in _HIGH_DF or (token or "").lower() in _STOP


def adjacent_phrases(request: str) -> list[str]:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]*", request or "") if w.lower() not in _STOP]
    pairs: list[str] = []
    for i in range(len(words) - 1):
        a, b = words[i], words[i + 1]
        if len(a) < 3 or len(b) < 3:
            continue
        pairs.append(f"{a} {b}")
    return pairs


def extract_terms(request: str, indexed: set[str]) -> dict[str, list[str]]:
    suffixes = index_suffixes(indexed)
    paths: list[str] = []
    identifiers: list[str] = []
    quoted: list[str] = []
    for m in _QUOTED_RE.finditer(request or ""):
        quoted.append(m.group(1).strip())
    for tok in re.findall(r"[A-Za-z0-9_./\\-]+", request or ""):
        n = tok.replace("\\", "/")
        suf = Path(n).suffix.lower()
        if "/" in n or (suf and suf in suffixes):
            paths.append(_norm(n))
        elif _IDENT_RE.fullmatch(tok):
            identifiers.append(tok)
    return {
        "paths": list(dict.fromkeys(paths)),
        "quoted": list(dict.fromkeys(quoted)),
        "identifiers": list(dict.fromkeys(identifiers)),
        "phrases": adjacent_phrases(request or ""),
        "originals": distinctive_tokens(request or ""),
    }


def _path_stem_match(indexed: set[str], token: str) -> list[str]:
    if not token:
        return []
    want = compact(token)
    base = token.lower()
    hits: list[str] = []
    for path in indexed:
        name = Path(path).name.lower()
        stem = file_stem(path)
        if compact(stem) == want or name == base or name.startswith(base + "."):
            hits.append(path)
            continue
        if want and len(want) >= 4 and compact(stem) == want:
            hits.append(path)
    return hits


def _exact_path(indexed: set[str], token: str) -> list[str]:
    n = _norm(token)
    if n in indexed:
        return [n]
    if n.lstrip("./") in indexed:
        return [n.lstrip("./")]
    return []


def _symbol_rows(repo: Any, project_id: str, identifiers: list[str]) -> list[dict[str, Any]]:
    """Tier 0 only: exact identifier hits. Never search_paths (substring)."""
    rows: list[dict[str, Any]] = []
    if repo is None:
        return rows
    exact = [t for t in identifiers if t and not is_high_df_token(t)]
    if hasattr(repo, "search_exact_identifiers") and exact:
        try:
            rows.extend(repo.search_exact_identifiers(project_id, exact, limit=20) or [])
        except Exception:
            pass
    if hasattr(repo, "symbols") and isinstance(getattr(repo, "symbols"), dict):
        want = {t.lower() for t in identifiers if not is_high_df_token(t)}
        want_c = {compact(t) for t in identifiers if not is_high_df_token(t)}
        for row in repo.symbols.values():
            name = str(row.get("name") or "")
            qn = str(row.get("qualified_name") or "")
            if name.lower() in want or qn.lower() in want or compact(name) in want_c:
                rows.append(dict(row))
    return rows


def _idf_weight(idf: dict[str, float], token: str) -> float:
    if not idf:
        return 2.0 if not is_high_df_token(token) else 0.2
    return float(idf.get(token.lower()) or idf.get(compact(token)) or (0.2 if is_high_df_token(token) else 1.2))


def _hit(path: str, *, symbol_id: str = "", name: str = "", start: Any = None, end: Any = None, tier: int = 0) -> dict[str, Any]:
    row: dict[str, Any] = {
        "file_path": _norm(path),
        "path": _norm(path),
        "tier": tier,
        "name": name,
    }
    if symbol_id:
        row["symbol_id"] = symbol_id
    if start:
        row["start_line"] = start
    if end:
        row["end_line"] = end
    return row


def attach_symbol_ids(
    hits: list[dict[str, Any]],
    *,
    repo: Any,
    project_id: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for h in hits:
        row = dict(h)
        if row.get("symbol_id"):
            out.append(row)
            continue
        path = _norm(str(row.get("file_path") or row.get("path") or ""))
        if repo is not None and hasattr(repo, "list_symbols_in_file") and path:
            try:
                syms = repo.list_symbols_in_file(project_id, path, limit=8) or []
            except Exception:
                syms = []
            if syms:
                row["symbol_id"] = str(syms[0].get("symbol_id") or "")
                row.setdefault("name", str(syms[0].get("name") or ""))
                if not row.get("start_line"):
                    row["start_line"] = syms[0].get("start_line")
                    row["end_line"] = syms[0].get("end_line")
        elif repo is not None and hasattr(repo, "symbols") and isinstance(repo.symbols, dict):
            for sid, sym in repo.symbols.items():
                if _norm(str(sym.get("file_path") or "")) == path:
                    row["symbol_id"] = str(sym.get("symbol_id") or sid)
                    row.setdefault("name", str(sym.get("name") or ""))
                    break
        out.append(row)
    return out


@dataclass
class GroundingResult:
    hits: list[dict[str, Any]] = field(default_factory=list)
    tier0_paths: list[str] = field(default_factory=list)
    tier1_paths: list[str] = field(default_factory=list)
    must_reuse: list[str] = field(default_factory=list)
    terms: dict[str, list[str]] = field(default_factory=dict)

    def all_paths(self) -> list[str]:
        return list(dict.fromkeys(self.tier0_paths + self.tier1_paths))


def _tier0(
    terms: dict[str, list[str]],
    indexed: set[str],
    *,
    repo: Any,
    project_id: str,
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: str, **kwargs: Any) -> None:
        n = _norm(path)
        if not n or n not in indexed or n in seen:
            return
        seen.add(n)
        hits.append(_hit(n, tier=0, **kwargs))

    for p in terms.get("paths") or []:
        for hit in _exact_path(indexed, p):
            add(hit)
        for hit in _path_stem_match(indexed, file_stem(p) or p):
            add(hit)
    originals = list(terms.get("quoted") or []) + list(terms.get("identifiers") or [])
    for tok in originals:
        for hit in _exact_path(indexed, tok):
            add(hit)
        for hit in _path_stem_match(indexed, tok):
            add(hit)
    idents = [t for t in originals if _IDENT_RE.fullmatch(t) and len(t) >= 3]
    for row in _symbol_rows(repo, project_id, idents):
        path = _norm(str(row.get("file_path") or row.get("path") or ""))
        add(
            path,
            symbol_id=str(row.get("symbol_id") or ""),
            name=str(row.get("name") or ""),
            start=row.get("start_line"),
            end=row.get("end_line"),
        )
    return hits


def _token_hits_path(path: str, token: str) -> bool:
    blob = _norm(path).lower()
    stem = file_stem(path).lower()
    t = (token or "").lower()
    if not t or len(t) < 3:
        return False
    return t in blob or compact(t) in compact(stem) or compact(t) == compact(stem)


def _tier1(
    request: str,
    terms: dict[str, list[str]],
    indexed: set[str],
    *,
    tier0: set[str],
    idf: dict[str, float],
    repo: Any = None,
    project_id: str = "",
) -> list[dict[str, Any]]:
    phrases = terms.get("phrases") or []
    originals = [t for t in (terms.get("originals") or []) if not is_high_df_token(t)]
    scored: dict[str, float] = {}
    token_hits: dict[str, set[str]] = {}
    for path in indexed:
        if path in tier0:
            continue
        matched: set[str] = set()
        weight = 0.0
        for tok in originals:
            if _token_hits_path(path, tok):
                matched.add(tok.lower())
                weight += _idf_weight(idf, tok)
        for phrase in phrases:
            bits = phrase.lower().split()
            if len(bits) >= 2 and all(_token_hits_path(path, b) for b in bits):
                matched.add(phrase.lower())
                weight += 3.0 + sum(_idf_weight(idf, b) for b in bits)
        if not matched:
            continue
        # Single high-DF token is not enough.
        distinctive = [t for t in matched if not is_high_df_token(t) and " " not in t]
        phrase_hit = any(" " in t for t in matched)
        unique_later = False
        token_hits[path] = matched
        if phrase_hit or len(distinctive) >= 2 or (len(distinctive) == 1 and weight >= _IDF_FLOOR + 1):
            scored[path] = weight
        elif len(distinctive) == 1:
            scored[path] = weight
            unique_later = True
            token_hits[path] = matched
        _ = unique_later

    # Uniqueness: a single distinctive token may promote if it hits exactly one file.
    by_token: dict[str, list[str]] = {}
    for path, matched in token_hits.items():
        for t in matched:
            if " " in t or is_high_df_token(t):
                continue
            by_token.setdefault(t, []).append(path)
    keep: dict[str, float] = {}
    for path, weight in scored.items():
        matched = token_hits.get(path) or set()
        distinctive = [t for t in matched if not is_high_df_token(t) and " " not in t]
        phrase_hit = any(" " in t for t in matched)
        if phrase_hit or len(distinctive) >= 2:
            keep[path] = weight
            continue
        if len(distinctive) == 1 and len(by_token.get(distinctive[0], [])) == 1:
            keep[path] = weight
    if repo is not None and hasattr(repo, "search_paths"):
        for tok in originals:
            if is_high_df_token(tok) or len(tok) < 4:
                continue
            try:
                rows = repo.search_paths(project_id, query=tok, limit=8) or []
            except Exception:
                rows = []
            found: list[str] = []
            for row in rows:
                p = _norm(str(row.get("file_path") or row.get("path") or ""))
                if p and p in indexed and p not in tier0:
                    found.append(p)
            found = list(dict.fromkeys(found))
            if len(found) == 1 and _idf_weight(idf, tok) >= _IDF_FLOOR:
                keep.setdefault(found[0], _idf_weight(idf, tok))
    ranked = sorted(keep.items(), key=lambda kv: (-kv[1], kv[0]))
    # At most one extra sibling per directory.
    used_dir: set[str] = set()
    hits: list[dict[str, Any]] = []
    for path, _w in ranked:
        parent = str(Path(path).parent).replace("\\", "/")
        if parent in used_dir:
            continue
        used_dir.add(parent)
        hits.append(_hit(path, tier=1))
        if len(hits) >= _TIER1_CAP:
            break
    _ = request
    return hits


def package_envelope(paths: list[str]) -> set[str]:
    prefs: set[str] = set()
    for p in paths:
        parts = _norm(p).split("/")
        if len(parts) >= 2:
            prefs.add(parts[0])
    return prefs


def merge_seed_hits(locate_hits: list[dict[str, Any]], grounded: GroundingResult) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for h in list(grounded.hits) + list(locate_hits or []):
        path = _norm(str(h.get("file_path") or h.get("path") or ""))
        sid = str(h.get("symbol_id") or "")
        key = sid or path
        if not key or key in seen:
            continue
        seen.add(key)
        row = dict(h)
        row["file_path"] = path or row.get("file_path")
        out.append(row)
    return out


def ground_request(
    ledger: PlanningLedger,
    *,
    indexed: set[str],
    repo: Any = None,
    project_id: str = "",
    idf: dict[str, float] | None = None,
) -> GroundingResult:
    """Resolve the original request (plus winner implies) against indexed files."""
    indexed = {_norm(p) for p in indexed if _norm(p)}
    request = ledger.original_request or ""
    wd = ledger.task_ledger.get("winning_design") or {}
    extra = ""
    if isinstance(wd, dict):
        extra = " ".join(str(x) for x in ((wd.get("files") or []) + [wd.get("implies") or ""]))
    blob = f"{request} {extra}".strip()

    # Request-only tier0 (stable across rounds; used for promotion eligibility)
    if not ledger.progress.get("request_tier0"):
        req_terms = extract_terms(request, indexed)
        req_t0 = _tier0(req_terms, indexed, repo=repo, project_id=project_id)
        ledger.progress["request_tier0"] = list(dict.fromkeys(_norm(h["file_path"]) for h in req_t0))

    terms = extract_terms(blob, indexed)
    weights = idf if idf is not None else {}
    if not weights and repo is not None and hasattr(repo, "get_project_idf") and project_id:
        try:
            weights = repo.get_project_idf(project_id) or {}
        except Exception:
            weights = {}
    tier0 = _tier0(terms, indexed, repo=repo, project_id=project_id)
    tier0_paths = [_norm(h["file_path"]) for h in tier0]
    tier1 = _tier1(
        blob,
        terms,
        indexed,
        tier0=set(tier0_paths),
        idf=weights,
        repo=repo,
        project_id=project_id,
    )
    hits = attach_symbol_ids(tier0 + tier1, repo=repo, project_id=project_id)
    must: list[str] = []
    for h in tier0:
        stem = file_stem(str(h.get("file_path") or ""))
        name = str(h.get("name") or "")
        for tok in (stem, name):
            if tok and tok.lower() not in {m.lower() for m in must}:
                must.append(tok)
    for ident in terms.get("identifiers") or []:
        if any(_path_stem_match(indexed, ident)):
            if ident not in must:
                must.append(ident)
    result = GroundingResult(
        hits=hits,
        tier0_paths=list(dict.fromkeys(tier0_paths)),
        tier1_paths=list(dict.fromkeys(_norm(h["file_path"]) for h in tier1)),
        must_reuse=must,
        terms=terms,
    )
    ledger.progress["grounded_paths"] = result.all_paths()
    # Promotion tier0 = request-named + winner (not full retrieval tier0)
    from app.planning.constraints import promotion_tier0_paths

    ledger.progress["grounded_tier0"] = sorted(promotion_tier0_paths(ledger) or set(result.tier0_paths))
    ledger.progress["grounded_tier1"] = result.tier1_paths
    ledger.progress["retrieval_tier0"] = result.tier0_paths
    ledger.progress["must_reuse"] = result.must_reuse
    ledger.progress["grounding_terms"] = {k: v[:12] for k, v in terms.items()}
    if weights:
        ledger.progress["idf"] = {k: float(v) for k, v in list(weights.items())[:400]}
    return result
