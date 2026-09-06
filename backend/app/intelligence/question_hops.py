"""Question-complete hops: resolve imports, score composition, scan shared-state keys.

Uses existing import parsers and indexed symbol names. No product/path regex gates.
"""

from __future__ import annotations

from posixpath import dirname, join, normpath
from typing import Any

from app.intelligence.cross_file import parse_js_import, parse_python_import
from app.intelligence.subject_grounding import distinctive_tokens

MAX_HOP_READS = 3
MAX_HOP_DEPTH = 2
MAX_INBOUND_NAMES = 2
MAX_SHARED_KEYS = 3

_CODE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".py", ".go")
_INDEX_FILES = ("index.ts", "index.tsx", "index.js", "index.jsx", "index.py")
_SHARED_LIB_NEEDLES = ("/lib/", "/utils/", "/util/", "/ui/")
_TEST_NEEDLES = ("/test/", "/tests/", "/__tests__/", ".test.", ".spec.", "_test.")
_BODY_KINDS = frozenset({"function", "method", "class", "constant", "variable"})
_KEY_CALLEES = (
    "set",
    "get",
    "remove",
    "store",
    "persist",
    "put",
    "fetch",
    "subscribe",
    "publish",
    "emit",
)

COMPOSITION_GAP_TEXT = (
    "No indexed file co-locates all requested pieces — analog is partial; "
    "do not treat it as the integration target without listing other tables."
)


def split_query_conjuncts(query: str) -> list[str]:
    """Split additive lists: '+' and parenthetical 'a + b + c'."""
    q = (query or "").strip()
    if not q:
        return []
    parts: list[str] = []
    rest = q
    start = 0
    while True:
        open_at = rest.find("(", start)
        if open_at < 0:
            break
        close_at = rest.find(")", open_at + 1)
        if close_at < 0:
            break
        inner = rest[open_at + 1 : close_at]
        if "+" in inner:
            parts.extend(inner.split("+"))
            rest = rest[:open_at] + " " + rest[close_at + 1 :]
            start = open_at
        else:
            start = close_at + 1
    if "+" in rest:
        parts.extend(rest.split("+"))
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = part.strip(" ,.")
        if len(cleaned) <= 3:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
        if len(out) >= 8:
            break
    return out


def hit_raw_blob(hit: dict[str, Any]) -> str:
    """Body including import lines — composition often lives on imports."""
    return " ".join(
        str(hit.get(k) or "")
        for k in (
            "file_path",
            "path",
            "qualified_name",
            "name",
            "chunk_text",
            "code",
            "body_snippet",
            "text",
        )
    )


def composition_score(hit: dict[str, Any], conjuncts: list[str]) -> int:
    if not conjuncts:
        return 0
    blob = hit_raw_blob(hit).lower()
    if not blob.strip():
        return 0
    score = 0
    for conjunct in conjuncts:
        tokens = distinctive_tokens(conjunct)
        if tokens and any(t.lower() in blob for t in tokens):
            score += 1
    return score


def composition_threshold(n_conjuncts: int) -> int:
    if n_conjuncts <= 0:
        return 0
    return max(1, n_conjuncts - 1) if n_conjuncts >= 3 else max(1, n_conjuncts)


def inbound_search_terms(
    path: str,
    symbols: list[Any] | None = None,
    *,
    limit: int = MAX_INBOUND_NAMES,
) -> list[str]:
    """File stem plus indexed body symbols — no source-text export regex."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        cleaned = (name or "").strip()
        if not cleaned or cleaned.lower() in seen or cleaned.lower() == "index":
            return
        seen.add(cleaned.lower())
        out.append(cleaned)

    stem = (path or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    _add(stem)
    for sym in symbols or []:
        kind = getattr(sym, "kind", None) or (sym.get("kind") if isinstance(sym, dict) else "")
        name = getattr(sym, "name", None) or (sym.get("name") if isinstance(sym, dict) else "")
        if str(kind).lower() not in _BODY_KINDS:
            continue
        _add(str(name))
        if len(out) >= limit:
            return out
    return out[:limit]


def extract_import_specs(body: str) -> list[tuple[str, list[str], bool]]:
    """Return (module_spec, imported_names, is_relative) via existing parsers."""
    out: list[tuple[str, list[str], bool]] = []
    seen: set[str] = set()
    for raw in (body or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        spec = ""
        names: list[str] = []
        is_relative = False
        if "from" in stripped and ("'" in stripped or '"' in stripped):
            ref = parse_js_import(stripped)
            spec = _quoted_spec(stripped) or ""
            names = list(ref.imported_names)
            is_relative = spec.startswith(".")
        elif stripped.startswith("from ") or stripped.startswith("import "):
            ref = parse_python_import(stripped)
            names = list(ref.imported_names)
            if ref.is_relative:
                dots = "." * max(ref.relative_dots, 1)
                mod = (ref.module_path or "").replace(".", "/")
                spec = dots + mod
                is_relative = True
            elif ref.module_path:
                spec = ref.module_path.replace(".", "/")
        if not spec or spec in seen:
            continue
        seen.add(spec)
        out.append((spec, names, is_relative))
    return out


def _quoted_spec(raw: str) -> str | None:
    for quote in ("'", '"'):
        start = raw.find(quote)
        if start < 0:
            continue
        end = raw.find(quote, start + 1)
        if end > start:
            return raw[start + 1 : end]
    return None


def resolve_relative_candidates(current_path: str, spec: str) -> list[str]:
    if not spec.startswith("."):
        return []
    current = (current_path or "").replace("\\", "/")
    base = dirname(current)
    joined = normpath(join(base, spec)).replace("\\", "/")
    if joined.startswith("../") or joined == "..":
        return []
    if any(joined.endswith(sfx) for sfx in _CODE_SUFFIXES):
        return [joined]
    candidates = [joined + sfx for sfx in _CODE_SUFFIXES]
    for index_name in _INDEX_FILES:
        candidates.append(f"{joined}/{index_name}")
    return candidates


def alias_stem(spec: str) -> str | None:
    if not spec or spec.startswith("."):
        return None
    cleaned = spec.split("?")[0].rstrip("/")
    leaf = cleaned.rsplit("/", 1)[-1]
    if not leaf:
        return None
    if "." in leaf:
        name, ext = leaf.rsplit(".", 1)
        if f".{ext}" in _CODE_SUFFIXES:
            leaf = name
    return leaf or None


def match_stem_paths(indexed_paths: list[str], stem: str) -> list[str]:
    stem_l = (stem or "").lower()
    if not stem_l:
        return []
    hits: list[str] = []
    for raw in indexed_paths:
        path = (raw or "").replace("\\", "/")
        if not path:
            continue
        base = path.rsplit("/", 1)[-1]
        name = base.rsplit(".", 1)[0] if "." in base else base
        parent = path.rsplit("/", 1)[0].rsplit("/", 1)[-1] if "/" in path else ""
        if name.lower() == stem_l:
            hits.append(path)
        elif parent.lower() == stem_l and name.lower() == "index":
            hits.append(path)
    return hits


def is_shared_lib_path(path: str) -> bool:
    p = (path or "").replace("\\", "/").lower()
    return any(n in p for n in _SHARED_LIB_NEEDLES)


def is_skip_hop_path(path: str) -> bool:
    p = (path or "").replace("\\", "/").lower()
    if not p or "node_modules" in p:
        return True
    return any(n in p for n in _TEST_NEEDLES)


def hop_rank_key(
    *,
    path: str,
    is_relative: bool,
    imported_names: list[str],
    query_tokens: list[str],
    is_inbound: bool,
) -> tuple[int, int, int, int]:
    p = (path or "").replace("\\", "/").lower()
    stem = p.rsplit("/", 1)[-1].split(".")[0]
    hay = " ".join([stem, *imported_names]).lower()
    overlap = sum(1 for t in query_tokens if t and t.lower() in hay)
    shared = 0 if is_shared_lib_path(path) else 1
    return (
        1 if is_relative else 0,
        overlap,
        shared,
        1 if is_inbound else 0,
    )


def extract_shared_state_keys(body: str, *, limit: int = MAX_SHARED_KEYS) -> list[str]:
    """First string argument of set/get/remove/store/persist/put-style calls."""
    out: list[str] = []
    seen: set[str] = set()
    for line in (body or "").splitlines():
        open_at = line.find("(")
        if open_at < 0:
            continue
        callee = line[:open_at].strip().split()[-1] if line[:open_at].strip() else ""
        callee_l = callee.lower()
        if not any(callee_l.endswith(verb) or verb in callee_l for verb in _KEY_CALLEES):
            if "storage" not in callee_l:
                continue
        spec = _quoted_spec(line[open_at:])
        if not spec or "://" in spec or spec.startswith("http"):
            continue
        low = spec.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(spec)
        if len(out) >= limit:
            break
    return out
