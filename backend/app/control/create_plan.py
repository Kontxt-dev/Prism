"""Partition edit targets and propose CREATE paths for greenfield features."""

from __future__ import annotations

import re
from typing import Any

_STOP = {
    "a", "an", "the", "to", "for", "of", "and", "or", "in", "on", "with", "from",
    "into", "real", "time", "push", "add", "create", "implement", "build", "new",
    "feature", "support", "that", "this", "turns", "from", "gate", "customer",
}

_DEMOTE_EMIT = re.compile(
    r"(^|/)(demos?|demo)/"
    r"|prometheus"
    r"|package-lock\.json"
    r"|(^|/)admin/"
    r"|landing/"
    r"|alembic/"
    r"|/\.git/",
    re.I,
)

# Never treat as EMIT (docs, locks, migrations scaffolding)
_NEVER_EMIT = re.compile(
    r"\.(md|mdx|txt|rst)$"
    r"|README"
    r"|PHASE\d+_README"
    r"|package-lock\.json"
    r"|yarn\.lock"
    r"|pnpm-lock"
    r"|alembic/(versions/|env\.py)",
    re.I,
)

_EMIT_HINT = re.compile(
    r"(routes?|router|handler|endpoint|service|api|__init__|index\.(ts|js|py)"
    r"|deps\.py|middleware|pubsub|signing|consent|enforce|token|evaluator|"
    r"revok|policy\.py|policy\.js|enforcement)",
    re.I,
)

_CODE_EXT = re.compile(r"\.(py|js|ts|tsx|jsx|go|rs)$", re.I)

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _norm(p: str) -> str:
    return p.replace("\\", "/").lstrip("./")


def is_never_emit_path(path: str) -> bool:
    n = _norm(path)
    return bool(_NEVER_EMIT.search(n))


def is_demoted_emit_path(path: str, *, query: str = "") -> bool:
    n = _norm(path)
    if is_never_emit_path(n):
        return True
    q = (query or "").lower()
    # Allow admin/metrics/demo if explicitly asked
    if "admin" in q and re.search(r"(^|/)admin(/|$)", n):
        return False
    if "metric" in q and "metric" in n.lower():
        return False
    if "demo" in q and "/demo" in n.lower():
        return False
    # Metrics *middleware* is often the wire point for behavior/telemetry features
    if "middleware" in n and re.search(r"metrics?", n, re.I):
        return False
    # Other metrics/prometheus paths stay read-only unless query asked for metrics
    if re.search(r"(^|/)metrics?(/|$)", n) and "middleware" not in n:
        return True
    return bool(_DEMOTE_EMIT.search(n))


def is_emit_path(path: str) -> bool:
    n = _norm(path)
    if is_never_emit_path(n) or is_demoted_emit_path(n):
        return False
    if not _CODE_EXT.search(n):
        return False
    return bool(_EMIT_HINT.search(n))


def slug_from_query(query: str, *, max_words: int = 4) -> str:
    q = (query or "").lower()
    words = [w for w in re.findall(r"[a-z][a-z0-9]+", q) if w not in _STOP]
    prefer = [
        w
        for w in words
        if w
        in {
            "slack",
            "pagerduty",
            "webhook",
            "alert",
            "alerts",
            "notify",
            "notification",
            "outbound",
            "integration",
            "events",
            "event",
            "baseline",
            "behavior",
            "behaviour",
            "risk",
            "scoring",
            "anomaly",
        }
        or len(w) > 4
    ]
    pick = (prefer or words)[:max_words]
    if not pick:
        return "feature_module"
    slug = _SLUG_RE.sub("_", "_".join(pick)).strip("_")
    return slug[:48] or "feature_module"


_BEHAVIOR_SEED_HINT = re.compile(
    r"evaluator|enforc|policy|middleware|revok|anomaly|baseline|"
    r"/services?/|/handlers?/|/domain/|/usecases?/|/internal/",
    re.I,
)


def _ext_of(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    if "." in base:
        ext = "." + base.rsplit(".", 1)[-1].lower()
        if ext in {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs"}:
            return ext
    return ".py"


def _parent_from_seed(seed: str) -> tuple[str, str] | None:
    """Infer CREATE parent dir + extension — always sibling of the seed file."""
    n = _norm(seed).lstrip("?")
    if not n or "alembic" in n.lower() or is_never_emit_path(n):
        return None
    parts = [p for p in n.split("/") if p]
    if not parts:
        return None
    ext = _ext_of(parts[-1])
    # True sibling: never invent or truncate package segments (works for any repo layout)
    parent = "/".join(parts[:-1]) if len(parts) > 1 else parts[0]
    if not parent or "alembic" in parent.lower():
        return None
    # Avoid dumping new modules into test trees
    if re.search(r"(^|/)(tests?|__tests__)(/|$)", parent, re.I):
        bits = parent.split("/")
        for i in range(len(bits) - 1, -1, -1):
            if bits[i].lower() in {"tests", "test", "__tests__"}:
                parent = "/".join(bits[:i]) or parent
                break
    return parent, ext


def _rank_seed_for_create(seed: str, *, prefer_behavior: bool) -> int:
    n = _norm(seed).lower()
    score = 0
    if _BEHAVIOR_SEED_HINT.search(n):
        score += 5
    if "/services/" in n or n.endswith("/services"):
        score += 3
    if prefer_behavior and re.search(r"auth|oauth|jwt|mint_token", n) and not re.search(
        r"revok|enforc|evaluat|policy|middleware", n
    ):
        score -= 3
    if "test" in n:
        score -= 2
    return score


def propose_create_paths(
    query: str,
    seed_paths: list[str],
    *,
    max_new: int = 1,
    indexed_paths: set[str] | None = None,
    prefer_behavior_layout: bool = False,
) -> list[str]:
    """Sibling-grounded CREATE candidates from pack seeds only; prefix with ? when new.

    Never invents repo-specific package names (e.g. a fixed policy_service path).
    Parent = directory inferred from highest-ranked seed in *this* pack.
    """
    if max_new <= 0:
        return []
    slug = slug_from_query(query)
    seeds = [
        _norm(p)
        for p in seed_paths
        if p
        and "alembic" not in _norm(p).lower()
        and not is_never_emit_path(p)
        and _CODE_EXT.search(_norm(p))
    ]
    seeds = sorted(
        seeds,
        key=lambda s: (-_rank_seed_for_create(s, prefer_behavior=prefer_behavior_layout), s),
    )

    parent = ""
    ext = ".py"
    for s in seeds:
        inferred = _parent_from_seed(s)
        if inferred:
            parent, ext = inferred
            break

    if not parent:
        # No usable seed — uncertain generic sibling under repo root language guess
        parent = "src"
        if re.search(r"\b(go|golang)\b", query or "", re.I):
            parent, ext = "internal", ".go"
        elif re.search(r"\b(rust|cargo)\b", query or "", re.I):
            parent, ext = "src", ".rs"
        elif re.search(r"\b(typescript|tsx|react)\b", query or "", re.I):
            parent, ext = "src", ".ts"
        elif re.search(r"\b(javascript|node)\b", query or "", re.I):
            parent, ext = "src", ".js"
        else:
            parent, ext = "src", ".py"

    if "alembic" in parent.lower():
        # Fall back to sibling of first non-migration seed, else src
        parent = "src"
        for s in seeds:
            inferred = _parent_from_seed(s)
            if inferred and "alembic" not in inferred[0].lower():
                parent, ext = inferred
                break

    candidates = [
        f"{parent}/{slug}{ext}",
        f"{parent}/{slug}_service{ext}" if not slug.endswith("service") else f"{parent}/{slug}{ext}",
    ]
    out: list[str] = []
    seen: set[str] = set()
    indexed = {_norm(p) for p in (indexed_paths or set())}
    for c in candidates:
        n = _norm(c)
        if n in seen:
            continue
        seen.add(n)
        if indexed and n in indexed:
            continue
        out.append(f"?{n}")
        if len(out) >= max_new:
            break
    if not out and max_new > 0:
        out.append(f"?{parent}/{slug}{ext}")
    return out[:max_new]


def partition_edit_targets(
    targets: list[dict[str, Any]],
    *,
    query: str = "",
    intent_kind: str = "implement_new",
    max_emit: int = 5,
    max_read: int = 8,
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """
    Returns (modify_emit_paths, read_anchor_paths, tagged_targets).
    tagged_targets get role emit|read|create_hint.
    """
    emit: list[str] = []
    read: list[str] = []
    tagged: list[dict[str, Any]] = []
    seen_e: set[str] = set()
    seen_r: set[str] = set()

    for t in targets:
        fp = t.get("file_path")
        if not fp:
            continue
        n = _norm(str(fp))
        row = dict(t)
        if intent_kind in {"locate", "explain"}:
            row["role"] = "read"
            if n not in seen_r:
                seen_r.add(n)
                read.append(n)
            tagged.append(row)
            continue
        if is_demoted_emit_path(n, query=query):
            row["role"] = "read"
            if n not in seen_r and len(read) < max_read:
                seen_r.add(n)
                read.append(n)
            tagged.append(row)
            continue
        if is_emit_path(n) and len(emit) < max_emit:
            row["role"] = "emit"
            if n not in seen_e:
                seen_e.add(n)
                emit.append(n)
            tagged.append(row)
        else:
            row["role"] = "read"
            if n not in seen_r and len(read) < max_read:
                seen_r.add(n)
                read.append(n)
            tagged.append(row)

    # If no emit found, take first non-demoted primaries as emit
    if not emit and intent_kind not in {"locate", "explain"}:
        for t in targets:
            fp = t.get("file_path")
            if not fp:
                continue
            n = _norm(str(fp))
            if is_demoted_emit_path(n, query=query):
                continue
            emit.append(n)
            if len(emit) >= min(3, max_emit):
                break

    return emit[:max_emit], read[:max_read], tagged


def detect_needs_create(
    query: str,
    *,
    pack: dict[str, Any] | None = None,
    intent_kind: str = "implement_new",
) -> bool:
    if intent_kind not in {"implement_new", "refactor", "test"}:
        return False
    q = (query or "").lower()
    if any(
        w in q
        for w in (
            "add",
            "create",
            "implement",
            "build",
            "new",
            "introduce",
            "support",
            "push",
            "integrate",
            "score",
            "scoring",
            "adaptive",
            "compute",
        )
    ):
        # Greenfield if no placement-like hits
        placement = re.compile(
            r"webhook|httpx|outbound|notify|slack|pagerduty|alert|integration",
            re.I,
        )
        for section in ("primary_evidence", "related_evidence", "definitions"):
            for item in (pack or {}).get(section) or []:
                if not isinstance(item, dict):
                    continue
                fp = str(item.get("file_path") or "")
                blob = fp + " " + str(item.get("qualified_name") or "")
                if placement.search(blob):
                    return False
        return True
    return intent_kind == "implement_new"
