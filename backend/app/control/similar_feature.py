"""Similar-feature (twin) discovery and role-budgeted change sets."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.control.create_plan import (
    is_demoted_emit_path,
    is_emit_path,
    is_never_emit_path,
    propose_create_paths,
)

# Role budgets (precision > dumping 24 noisy paths)
MAX_EMIT = 8
MAX_TEST = 4
MAX_READ = 6
MAX_CONFIG = 3
MAX_CREATE = 2
SOFT_CHANGE_SET_CAP = MAX_EMIT + MAX_TEST + MAX_READ + MAX_CONFIG + MAX_CREATE + 2

# Prefer these labels when query mentions behavior/anomaly (before generic auth)
_BEHAVIORAL = [
    (
        "behavior",
        re.compile(
            r"baseline|behavior|behaviour|anomaly|anomal|spike|rate.?limit|"
            r"actions.?/?min|novel|unusual.?meta|evaluator|enforcement",
            re.I,
        ),
    ),
    ("enforce", re.compile(r"enforc|allow|deny|shadow|gate|scope.?shrink", re.I)),
    ("policy", re.compile(r"policy|policies|rule[_-]?engine|evaluator", re.I)),
    ("revoke", re.compile(r"revok|revoke_token|token.?revocation", re.I)),
    ("metrics", re.compile(r"metric|middleware|actions.?per|telemetry", re.I)),
    ("consent", re.compile(r"consent|step[-_]?up|approve", re.I)),
    ("webhook", re.compile(r"webhook|httpx|outbound|callback", re.I)),
    ("notify", re.compile(r"notify|slack|pagerduty|alert|notification", re.I)),
    ("auth", re.compile(r"auth|oauth|token|jwt|session", re.I)),
    ("billing", re.compile(r"billing|payment|invoice|stripe", re.I)),
]

_TEST_RE = re.compile(r"(^|/)(tests?|__tests__)/|_test\.|test_|\.test\.", re.I)
_CONFIG_RE = re.compile(r"(^|/)(config|settings)\.[a-z]+$|\.env|pyproject|package\.json$", re.I)
_CODE_EXT = re.compile(r"\.(py|js|ts|tsx|jsx|go|rs)$", re.I)
_REVOK_PATH = re.compile(r"revok", re.I)

# Generic path boosts for behavior/anomaly features (any repo vocabulary)
_BEHAVIOR_PATH_BOOST = re.compile(
    r"evaluator|enforc|policy|/services?/|/handlers?/|/middleware|"
    r"anomaly|baseline|rate.?limit|revok|telemetry|metrics?.*/middleware",
    re.I,
)


def _norm(p: str) -> str:
    return p.replace("\\", "/").lstrip("./").lstrip("?")


def _iter_pack_items(pack: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not pack:
        return []
    out: list[dict[str, Any]] = []
    for section in ("primary_evidence", "related_evidence", "definitions"):
        for item in pack.get(section) or []:
            if isinstance(item, dict) and (item.get("file_path") or item.get("path")):
                out.append(item)
    repo_map = pack.get("repository_map")
    rows: list[Any] = []
    if isinstance(repo_map, list):
        rows = repo_map
    elif isinstance(repo_map, dict):
        for k in ("files", "symbols"):
            rows.extend(repo_map.get(k) or [])
    for item in rows:
        if isinstance(item, dict) and (item.get("file_path") or item.get("path")):
            out.append(item)
        elif isinstance(item, str):
            out.append({"file_path": item})
    return out


def _path_of(item: dict[str, Any]) -> str:
    return _norm(str(item.get("file_path") or item.get("path") or ""))


def query_wants_behavior(query: str) -> bool:
    q = (query or "").lower()
    return bool(
        re.search(
            r"baseline|behavior|behaviour|anomaly|spike|actions.?/?min|"
            r"novel.?action|unusual.?meta|rate.?limit|scope.?shrink",
            q,
            re.I,
        )
    )


def _score_behavioral(query: str, path: str, qn: str = "") -> tuple[int, str]:
    blob = f"{path} {qn}"
    q = (query or "").lower()
    best = 0
    label = ""
    for name, rx in _BEHAVIORAL:
        hit_path = bool(rx.search(blob))
        hit_q = name in q or bool(rx.search(q))
        score = 0
        if hit_path:
            score += 3
        if hit_q and hit_path:
            score += 5
        if hit_q and not hit_path:
            score += 1
        # Behavior queries: prefer evaluator/enforcement paths over mint_token/auth noise
        if name == "behavior" and query_wants_behavior(query):
            if _BEHAVIOR_PATH_BOOST.search(path):
                score += 6
            if "mint_token" in blob.lower() and "revok" not in blob.lower():
                score -= 2
        if name == "auth" and query_wants_behavior(query):
            score = max(0, score - 2)  # demote generic auth when behavior is the ask
        if score > best:
            best = score
            label = name
    if is_emit_path(path) and not is_demoted_emit_path(path, query=query):
        best += 1
    if query_wants_behavior(query) and _BEHAVIOR_PATH_BOOST.search(path):
        best += 2
    return best, label


@dataclass
class TwinInfo:
    kind: str  # behavioral | layout | none
    label: str = ""
    why: str = ""
    seed_paths: list[str] = field(default_factory=list)


@dataclass
class ChangeSetItem:
    path: str
    role: str  # create | emit | read | test | config
    why: str = ""


@dataclass
class TwinChangeSet:
    twin: TwinInfo
    items: list[ChangeSetItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    placement_confidence: float = 0.0

    def paths_for(self, *roles: str) -> list[str]:
        return [i.path for i in self.items if i.role in roles]

    def summary(self) -> dict[str, Any]:
        return {
            "twin_kind": self.twin.kind,
            "twin_label": self.twin.label,
            "twin_why": self.twin.why,
            "twin_seeds": self.twin.seed_paths[:6],
            "count": len(self.items),
            "placement_confidence": self.placement_confidence,
            "roles": {
                r: sum(1 for i in self.items if i.role == r)
                for r in ("create", "emit", "read", "test", "config")
            },
            "paths": [
                {"path": i.path, "role": i.role, "why": i.why} for i in self.items
            ],
        }


def find_similar_feature(
    query: str,
    pack: dict[str, Any] | None,
) -> TwinInfo:
    items = _iter_pack_items(pack)
    scored: list[tuple[int, str, str, str]] = []
    for it in items:
        fp = _path_of(it)
        if not fp or is_demoted_emit_path(fp, query=query) or is_never_emit_path(fp):
            continue
        if not _CODE_EXT.search(fp) and not _TEST_RE.search(fp):
            continue
        qn = str(it.get("qualified_name") or "")
        score, label = _score_behavioral(query, fp, qn)
        if score > 0:
            scored.append((score, fp, label, qn))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if scored and scored[0][0] >= 3:
        # Prefer diversity: evaluator + enforce + revoke when behavior query
        seeds: list[str] = []
        seen: set[str] = set()
        labels_seen: set[str] = set()
        for score, fp, lab, _ in scored:
            if fp in seen:
                continue
            if query_wants_behavior(query) and lab == "auth" and "behavior" in {
                x[2] for x in scored[:8]
            }:
                continue
            seen.add(fp)
            seeds.append(fp)
            labels_seen.add(lab)
            if len(seeds) >= 5:
                break
        label = scored[0][2] or "pattern"
        if query_wants_behavior(query) and any(
            x[2] == "behavior" for x in scored[:5]
        ):
            label = "behavior"
        return TwinInfo(
            kind="behavioral",
            label=label,
            why=f"Nearest {label} seam in pack — clone this wiring style",
            seed_paths=seeds,
        )

    layout: list[str] = []
    for it in items:
        fp = _path_of(it)
        if not fp or is_demoted_emit_path(fp, query=query) or is_never_emit_path(fp):
            continue
        if not _CODE_EXT.search(fp):
            continue
        if "/services/" in fp or "/app/api/" in fp or "/handlers/" in fp or "/src/" in fp:
            layout.append(fp)
        if len(layout) >= 5:
            break
    if not layout:
        for it in items:
            fp = _path_of(it)
            if fp and _CODE_EXT.search(fp) and not is_demoted_emit_path(fp, query=query):
                layout.append(fp)
            if len(layout) >= 5:
                break
    if layout:
        return TwinInfo(
            kind="layout",
            label="package_layout",
            why="No behavioral twin — clone how services/APIs are laid out here",
            seed_paths=layout,
        )
    return TwinInfo(kind="none", why="No twin found — thin pack", seed_paths=[])


def _assign_role(path: str, query: str, *, default_emit_why: str) -> tuple[str, str]:
    """Return (role, why). Never emit markdown/demos/admin/alembic."""
    if is_never_emit_path(path) or is_demoted_emit_path(path, query=query):
        return "read", "demoted — read only"
    if _TEST_RE.search(path):
        return "test", "related test"
    if _CONFIG_RE.search(path):
        return "config", "related config"
    if not _CODE_EXT.search(path):
        return "read", "non-code — read only"
    if is_emit_path(path):
        return "emit", default_emit_why
    return "read", "pack read"


def _apply_role_budgets(items: list[ChangeSetItem]) -> tuple[list[ChangeSetItem], list[str]]:
    """Keep high-value roles within budgets; overflow emit→read."""
    warnings: list[str] = []
    budgets = {
        "create": MAX_CREATE,
        "emit": MAX_EMIT,
        "test": MAX_TEST,
        "config": MAX_CONFIG,
        "read": MAX_READ,
    }
    counts = {k: 0 for k in budgets}
    kept: list[ChangeSetItem] = []
    # Prefer create, emit (behavior paths first), test, config, read
    def sort_key(i: ChangeSetItem) -> tuple:
        pri = {"create": 0, "emit": 1, "test": 2, "config": 3, "read": 4}.get(i.role, 9)
        boost = 0 if _BEHAVIOR_PATH_BOOST.search(i.path) or _REVOK_PATH.search(i.path) else 1
        return (pri, boost, i.path)

    for i in sorted(items, key=sort_key):
        role = i.role
        if counts[role] >= budgets[role]:
            if role == "emit" and counts["read"] < budgets["read"]:
                kept.append(ChangeSetItem(path=i.path, role="read", why=i.why + " (emit budget→read)"))
                counts["read"] += 1
                continue
            if role in {"test", "config"} and counts["read"] < budgets["read"]:
                kept.append(ChangeSetItem(path=i.path, role="read", why=i.why + " (budget→read)"))
                counts["read"] += 1
                continue
            continue
        kept.append(i)
        counts[role] += 1
    if len(items) > len(kept):
        warnings.append(
            f"change_set role-budgeted ({len(items)}→{len(kept)}; "
            f"emit≤{MAX_EMIT} test≤{MAX_TEST} read≤{MAX_READ})"
        )
    return kept, warnings


def build_change_set(
    query: str,
    pack: dict[str, Any] | None,
    *,
    twin: TwinInfo | None = None,
    indexed_paths: set[str] | None = None,
    needs_create: bool = True,
    soft_cap: int = SOFT_CHANGE_SET_CAP,
) -> TwinChangeSet:
    twin = twin or find_similar_feature(query, pack)
    items: list[ChangeSetItem] = []
    seen: set[str] = set()
    warnings: list[str] = []

    def _add(path: str, role: str, why: str) -> None:
        n = _norm(path) if role != "create" else path
        key = _norm(path)
        if not key or key in seen:
            return
        if role == "emit" and (is_never_emit_path(key) or not _CODE_EXT.search(key)):
            role, why = "read", "forced read — not emit-able"
        seen.add(key)
        items.append(ChangeSetItem(path=n if role != "create" else path, role=role, why=why))

    for fp in twin.seed_paths:
        role, why = _assign_role(fp, query, default_emit_why=f"twin {twin.label or twin.kind} emit")
        if role == "read" and why.startswith("demoted"):
            _add(fp, "read", why)
        elif role == "test":
            _add(fp, "test", "twin test style")
        elif role == "config":
            _add(fp, "config", "twin config")
        elif role == "emit":
            _add(fp, "emit", why)
        else:
            _add(fp, "read", "twin read anchor")

    for it in _iter_pack_items(pack):
        fp = _path_of(it)
        if not fp:
            continue
        role, why = _assign_role(fp, query, default_emit_why="pack emit/wire")
        # Revoke paths: keep as emit when feature mentions revocation / behavior high-risk
        if _REVOK_PATH.search(fp) and _CODE_EXT.search(fp) and not is_demoted_emit_path(fp, query=query):
            if re.search(r"revok|behavior|spike|baseline|token", query or "", re.I):
                role, why = "emit", "revoke/wire anchor"
        _add(fp, role, why)

    if needs_create:
        seeds = [
            i.path
            for i in items
            if i.role == "emit" and _BEHAVIOR_PATH_BOOST.search(i.path)
        ] or [i.path for i in items if i.role == "emit"] or twin.seed_paths
        # Drop alembic/readme from seeds
        seeds = [
            s
            for s in seeds
            if s and "alembic" not in s.lower() and not s.lower().endswith(".md")
        ]
        for c in propose_create_paths(
            query,
            seeds,
            max_new=MAX_CREATE,
            indexed_paths=indexed_paths,
            prefer_behavior_layout=query_wants_behavior(query),
        ):
            _add(c, "create", "proposed new module (sibling of twin)")

    items, bw = _apply_role_budgets(items)
    warnings.extend(bw)

    # Placement confidence: twin quality + emit code density
    emit_n = sum(1 for i in items if i.role == "emit")
    create_n = sum(1 for i in items if i.role == "create")
    place = 0.35
    if twin.kind == "behavioral":
        place += 0.35
    elif twin.kind == "layout":
        place += 0.15
    place += min(0.25, emit_n * 0.04)
    if needs_create and create_n:
        place += 0.05
    if twin.kind == "none":
        place = min(place, 0.4)
    place = round(min(1.0, place), 3)

    roles = {i.role for i in items}
    if needs_create and "create" not in roles:
        warnings.append("change_set missing CREATE role")
    if "emit" not in roles and "read" in roles:
        warnings.append("change_set has no emit — host may need to pick wire point")
    if twin.kind == "none":
        warnings.append("no twin — layout/behavior uncovered")

    return TwinChangeSet(
        twin=twin,
        items=items[:soft_cap],
        warnings=warnings,
        placement_confidence=place,
    )


def change_set_to_spec_lists(
    cs: TwinChangeSet,
) -> tuple[list[str], list[str], list[str]]:
    """Returns (create, modify/emit, read_anchors)."""
    create = [i.path for i in cs.items if i.role == "create"]
    modify = [i.path for i in cs.items if i.role == "emit"]
    read = [i.path for i in cs.items if i.role in {"read", "test", "config"}]
    return create, modify, read


def format_change_set_block(cs: TwinChangeSet) -> str:
    if not cs.items:
        return "(empty — explore carefully)"
    lines = []
    for i in cs.items:
        why = f" — {i.why}" if i.why else ""
        lines.append(f"- [{i.role.upper()}] {i.path}{why}")
    return "\n".join(lines)


def format_skeletons_block(pack: dict[str, Any] | None, paths: list[str]) -> str:
    want = {_norm(p) for p in paths}
    by_path: dict[str, list[str]] = {}
    for it in _iter_pack_items(pack):
        fp = _path_of(it)
        if fp not in want:
            continue
        qn = it.get("qualified_name") or it.get("name") or it.get("kind")
        start = it.get("start_line")
        end = it.get("end_line")
        bit = str(qn) if qn else "symbol"
        if start is not None:
            bit += f" @{start}" + (f"-{end}" if end is not None else "")
        by_path.setdefault(fp, [])
        if bit not in by_path[fp]:
            by_path[fp].append(bit)
    if not by_path:
        return "\n".join(f"- {p}" for p in paths[:16]) or "(none)"
    lines = []
    for fp in paths:
        n = _norm(fp)
        if n not in by_path and not str(fp).startswith("?"):
            if n in want:
                lines.append(f"- {fp}")
            continue
        qns = by_path.get(n) or []
        if qns:
            lines.append(f"- {fp}: " + "; ".join(qns[:6]))
        elif str(fp).startswith("?"):
            lines.append(f"- {fp} (new)")
    return "\n".join(lines) if lines else "(none)"


def exemplar_snippets_from_pack(
    pack: dict[str, Any] | None,
    emit_paths: list[str],
    *,
    max_exemplars: int = 4,
    max_chars_each: int = 1200,
) -> str:
    """Deep snippets from twin/emit code only — never README/md/demos."""
    want = {_norm(p) for p in emit_paths}
    # Prefer behavior-boosted paths first
    ordered = sorted(
        want,
        key=lambda p: (0 if _BEHAVIOR_PATH_BOOST.search(p) or _REVOK_PATH.search(p) else 1, p),
    )
    chunks: list[str] = []
    used: set[str] = set()
    for prefer in ordered:
        for it in _iter_pack_items(pack):
            fp = _path_of(it)
            if fp != prefer or fp in used:
                continue
            if is_demoted_emit_path(fp) or is_never_emit_path(fp) or not _CODE_EXT.search(fp):
                continue
            text = it.get("chunk_text") or it.get("snippet") or it.get("content") or ""
            if not text or len(str(text).strip()) < 20:
                continue
            qn = it.get("qualified_name") or ""
            start = it.get("start_line") or "?"
            end = it.get("end_line") or "?"
            body = str(text)[:max_chars_each]
            chunks.append(f"### {fp}:{start}-{end} {qn}\n```\n{body}\n```")
            used.add(fp)
            break
        if len(chunks) >= max_exemplars:
            break
    return "\n\n".join(chunks) if chunks else "(no deep exemplars — Read CHANGE SET paths)"


def placement_search_boost(query: str) -> str:
    """Extra retrieval tokens for implement placement — query-derived, repo-agnostic."""
    base = (query or "").strip()
    if not query_wants_behavior(base):
        return base
    # Generic domain vocabulary only — never pin a vendor package name
    extra = (
        "evaluator enforce enforcement policy baseline behavior "
        "middleware metrics revoke rate_limit anomaly scope handlers services"
    )
    return f"{base} {extra}"
