"""Hard filters for CHANGE SET promotion. Graph walk stays unbounded."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.intelligence.test_paths import is_test_file
from app.planning.ledger import PlanningLedger
from app.planning.question_compiler import paths_from_implies

HUB_FANIN = 8
READ_CAP = 6


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip()


def _blob(ledger: PlanningLedger) -> str:
    parts = [ledger.original_request or ""]
    intent = ledger.task_ledger.get("intent") or {}
    parts.extend(str(x) for x in (intent.get("non_goals") or []))
    for log in ledger.task_ledger.get("answer_log") or []:
        parts.append(str(log.get("implies") or ""))
    wd = ledger.task_ledger.get("winning_design") or {}
    if isinstance(wd, dict):
        parts.append(str(wd.get("implies") or ""))
        parts.append(str(wd.get("summary") or ""))
    return " ".join(parts).lower()


@dataclass
class ConstraintParse:
    no_backend: bool = False
    no_new_api: bool = False
    no_per_file_fanout: bool = False
    must_reuse: list[str] = field(default_factory=list)
    max_sibling_modifies: int | None = None

    def has_hard_filters(self) -> bool:
        return bool(
            self.no_backend
            or self.no_new_api
            or self.no_per_file_fanout
            or self.max_sibling_modifies is not None
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_constraints(ledger: PlanningLedger) -> ConstraintParse:
    """Read constraints from LLM semantic_parse; merge winner must-reuse stems."""
    sp_raw = ledger.progress.get("semantic_parse") or {}
    cons_raw = sp_raw.get("constraints") if isinstance(sp_raw, dict) else {}
    if not isinstance(cons_raw, dict):
        cons_raw = {}

    no_backend = bool(cons_raw.get("no_backend"))
    no_new_api = bool(cons_raw.get("no_new_api"))
    fanout = bool(cons_raw.get("no_per_file_fanout"))
    max_sib = cons_raw.get("max_sibling_modifies")
    max_sib_int = int(max_sib) if max_sib is not None else (1 if fanout else None)

    must: list[str] = []
    for p in cons_raw.get("must_reuse_paths") or []:
        stem = Path(_norm(str(p))).stem
        if stem and stem.lower() not in {m.lower() for m in must}:
            must.append(stem)
    for stem in ledger.progress.get("must_reuse") or []:
        if stem and str(stem).lower() not in {m.lower() for m in must}:
            must.append(str(stem))
    wd = ledger.task_ledger.get("winning_design") or {}
    for p in (wd.get("files") or []) if isinstance(wd, dict) else []:
        stem = Path(_norm(str(p))).stem
        if stem and stem.lower() not in {m.lower() for m in must}:
            must.append(stem)

    parsed = ConstraintParse(
        no_backend=no_backend,
        no_new_api=no_new_api,
        no_per_file_fanout=fanout,
        must_reuse=must,
        max_sibling_modifies=max_sib_int,
    )
    ledger.progress["constraints"] = parsed.to_dict()
    return parsed


def is_types_trap(path: str) -> bool:
    name = Path(_norm(path)).stem.lower()
    return name in {"types", "utils", "index", "constants"}


def is_generated_path(path: str) -> bool:
    """Generated route/type artifacts must never be MODIFY targets."""
    n = _norm(path).lower()
    if "/+types/" in n or n.endswith("/+types"):
        return True
    if "react-router/types/" in n:
        return True
    if "/__generated__/" in n:
        return True
    stem = Path(n).stem.lower()
    if stem.endswith(".gen") or n.endswith(".gen.ts") or n.endswith(".gen.tsx"):
        return True
    return False


def promotion_tier0_paths(ledger: PlanningLedger) -> set[str]:
    """Paths eligible for hard MODIFY promotion: impl seeds + winner."""
    out: set[str] = set()
    for p in ledger.progress.get("impl_seeds") or ledger.progress.get("request_tier0") or []:
        n = _norm(str(p))
        if n:
            out.add(n)
    sp = ledger.progress.get("semantic_parse") or {}
    dp = sp.get("decision_pattern") if isinstance(sp, dict) else {}
    if isinstance(dp, dict):
        for key in ("impl_files", "create_paths"):
            for p in dp.get(key) or []:
                n = _norm(str(p))
                if n:
                    out.add(n)
    if isinstance(sp, dict):
        grounding = sp.get("grounding") if isinstance(sp.get("grounding"), dict) else {}
        for p in (grounding.get("impl_seeds") or []):
            n = _norm(str(p))
            if n:
                out.add(n)
    out |= winner_paths(ledger)
    return out


def winner_paths(ledger: PlanningLedger) -> set[str]:
    wd = ledger.task_ledger.get("winning_design") or {}
    files: set[str] = set()
    if isinstance(wd, dict):
        files |= {_norm(str(p)) for p in (wd.get("files") or []) if p}
        files |= {_norm(p) for p in paths_from_implies(str(wd.get("implies") or ""))}
    return {p for p in files if p}


def path_matches_tokens(path: str, tokens: list[str] | set[str]) -> bool:
    n = _norm(path).lower()
    stem = Path(_norm(path)).stem.lower()
    compact_stem = stem.replace("-", "").replace("_", "")
    for tok in tokens:
        raw = str(tok or "").strip()
        if not raw or len(raw) < 3:
            continue
        tl = raw.replace("\\", "/").lower()
        compact_t = tl.replace("-", "").replace("_", "")
        if "/" in tl or Path(tl).suffix:
            nt = _norm(raw).lower()
            if n == nt or n.endswith("/" + nt.lstrip("./")):
                return True
            if Path(nt).name.lower() == Path(n).name:
                return True
            continue
        if compact_t == compact_stem or stem == tl:
            return True
        if len(compact_t) >= 5 and compact_stem.startswith(compact_t):
            return True
    return False


def should_prune(ledger: PlanningLedger, constraints: ConstraintParse | None = None) -> bool:
    cons = constraints or parse_constraints(ledger)
    return ledger.has_winning_design() or cons.has_hard_filters()


def _backend_language(path: str, languages: dict[str, str]) -> bool:
    lang = str(languages.get(_norm(path)) or languages.get(path) or "").lower()
    if lang in {"python", "py", "go", "java", "ruby", "php", "csharp", "rust"}:
        return True
    if lang in {"typescript", "javascript", "tsx", "jsx", "vue"}:
        return False
    return False


def _exclude_backend(path: str, ledger: PlanningLedger, constraints: ConstraintParse) -> bool:
    if not constraints.no_backend:
        return False
    languages = ledger.progress.get("file_languages") or {}
    if languages and _backend_language(path, languages):
        return True
    domain = str((ledger.progress.get("file_domains") or {}).get(_norm(path)) or "").lower()
    suffix = Path(_norm(path)).suffix.lower()
    if domain == "frontend" or suffix in {".tsx", ".jsx", ".vue"}:
        return False
    if domain in {"database", "api"}:
        return True
    grounded = {_norm(p) for p in (ledger.progress.get("grounded_paths") or []) if p}
    winner = winner_paths(ledger)
    keep_prefixes = {p.split("/")[0] for p in (grounded | winner) if "/" in p}
    top = _norm(path).split("/")[0] if "/" in _norm(path) else ""
    if keep_prefixes and top and top not in keep_prefixes:
        return True
    return False


def _exclude_api(path: str, ledger: PlanningLedger, constraints: ConstraintParse) -> bool:
    if not constraints.no_new_api:
        return False
    n = _norm(path)
    if n in winner_paths(ledger):
        return False
    if n in {_norm(p) for p in (ledger.progress.get("grounded_paths") or []) if p}:
        return False
    if n in {_norm(p) for p in (ledger.progress.get("grounded_tier0") or []) if p}:
        return False
    domain = str((ledger.progress.get("file_domains") or {}).get(n) or "").lower()
    suffix = Path(n).suffix.lower()
    if suffix in {".tsx", ".jsx", ".vue"}:
        return False
    if domain == "api":
        return True
    parent_parts = [x.lower() for x in str(Path(n).parent).replace("\\", "/").split("/") if x]
    return "api" in parent_parts or "routers" in parent_parts


def _read_score(
    path: str,
    request: str,
    reuse: list[str],
    *,
    seed: bool = False,
    idf: dict[str, float] | None = None,
    dist: int | None = None,
) -> int:
    from app.planning.analog_paths import analog_score
    from app.planning.grounding import distinctive_tokens, is_high_df_token

    score = analog_score(path, request=request, must_reuse=reuse)
    if seed:
        score += 2
    weights = idf or {}
    stem = Path(_norm(path)).stem.lower()
    for tok in distinctive_tokens(request):
        if is_high_df_token(tok):
            continue
        if tok.lower() in stem or tok.lower().replace("-", "").replace("_", "") in stem.replace("-", "").replace("_", ""):
            score += int(float(weights.get(tok.lower()) or 0))
    if dist is not None:
        score += max(0, 6 - int(dist))
    name = Path(_norm(path)).stem.lower()
    if name in {"utils", "types", "index", "constants"}:
        score -= 8
    return score


def _blocked(path: str, ledger: PlanningLedger, constraints: ConstraintParse) -> bool:
    if is_types_trap(path) or is_test_file(path):
        return True
    if _exclude_backend(path, ledger, constraints):
        return True
    if _exclude_api(path, ledger, constraints):
        return True
    return False


def _cap_busy_suffix_dirs(
    modify: set[str],
    read: set[str],
    by_dir: dict[str, list[str]],
    ledger: PlanningLedger,
    winner: set[str],
    reuse: list[str],
) -> tuple[set[str], set[str]]:
    """Many same-suffix files in one dir → protected + 1 MODIFY and 1 READ analog."""
    tier0 = promotion_tier0_paths(ledger)
    for _directory, paths in by_dir.items():
        by_suffix: dict[str, list[str]] = defaultdict(list)
        for p in paths:
            by_suffix[Path(p).suffix.lower()].append(p)
        for _suf, group in by_suffix.items():
            if len(group) <= HUB_FANIN:
                continue
            mods = [p for p in group if p in modify]
            protected = [
                p
                for p in mods
                if p in tier0 or path_matches_tokens(p, reuse) or path_matches_tokens(p, winner)
            ]
            keep = set(protected)
            if not keep and mods:
                keep.add(mods[0])
            elif not keep and group:
                keep.add(group[0])
            analog_kept = False
            for p in group:
                if p in keep:
                    modify.add(p)
                    read.discard(p)
                    continue
                modify.discard(p)
                if not analog_kept:
                    read.add(p)
                    analog_kept = True
                else:
                    read.discard(p)
    return modify, read


def select_promotions(
    *,
    seed_paths: list[str],
    in_scope: set[str],
    ledger: PlanningLedger,
    constraints: ConstraintParse,
    indexed: set[str],
) -> dict[str, str]:
    """Return path → modify | read | skip. Unbounded walk already produced candidates."""
    seeds = [_norm(p) for p in seed_paths if _norm(p)]
    indexed_n = {_norm(p) for p in indexed if _norm(p)}
    winner = winner_paths(ledger)
    reuse = list(constraints.must_reuse or [])
    candidates = set(seeds) | {_norm(p) for p in in_scope}
    for path in indexed_n:
        if path_matches_tokens(path, winner) or path_matches_tokens(path, reuse):
            candidates.add(path)
    for p in ledger.progress.get("grounded_paths") or []:
        n = _norm(str(p))
        if n in indexed_n:
            candidates.add(n)

    by_dir: dict[str, list[str]] = defaultdict(list)
    for path in sorted(candidates):
        if is_types_trap(path) or is_test_file(path):
            continue
        by_dir[str(Path(path).parent).replace("\\", "/")].append(path)

    if not should_prune(ledger, constraints):
        modify = {p for p in candidates if not is_types_trap(p)}
        read: set[str] = set()
        modify, read = _cap_busy_suffix_dirs(modify, read, by_dir, ledger, winner, reuse)
        out = {p: "modify" for p in modify}
        for p in read:
            out.setdefault(p, "read")
        return out

    modify = set()
    read = set()

    def is_promote_modify(path: str) -> bool:
        return path_matches_tokens(path, winner) or path_matches_tokens(path, reuse)

    for path in candidates:
        if _blocked(path, ledger, constraints) or is_generated_path(path):
            continue
        if is_promote_modify(path):
            modify.add(path)

    for path in seeds:
        if path in modify or _blocked(path, ledger, constraints):
            continue
        read.add(path)

    if constraints.no_per_file_fanout:
        cap = constraints.max_sibling_modifies if constraints.max_sibling_modifies is not None else 1
        tier0 = promotion_tier0_paths(ledger)
        for _directory, paths in by_dir.items():
            mods = [p for p in paths if p in modify]
            if len(mods) <= cap:
                others = [p for p in paths if p not in modify]
                if len(others) <= 1:
                    if others:
                        read.add(others[0])
                    continue
                analog = others[0]
                for p in others:
                    read.discard(p)
                    modify.discard(p)
                read.add(analog)
                continue
            protected = [
                p
                for p in mods
                if p in tier0 or path_matches_tokens(p, reuse) or path_matches_tokens(p, winner)
            ]
            keep = set(protected)
            for p in mods:
                if p in keep:
                    continue
                if len(keep) < cap:
                    keep.add(p)
                else:
                    modify.discard(p)
            others = [p for p in paths if p not in modify]
            if len(others) <= 1:
                if others:
                    read.add(others[0])
                continue
            analog = others[0]
            for p in others:
                read.discard(p)
                modify.discard(p)
            read.add(analog)

    modify, read = _cap_busy_suffix_dirs(modify, read, by_dir, ledger, winner, reuse)

    for _directory, paths in by_dir.items():
        if len(paths) <= HUB_FANIN:
            continue
        analog_kept = False
        for p in paths:
            if p in modify:
                continue
            if not analog_kept and p in read:
                analog_kept = True
                continue
            read.discard(p)

    request = ledger.original_request or ""
    idf = ledger.progress.get("idf") or {}
    distances = ledger.progress.get("graph_distance") or {}
    seed_set = set(seeds)

    def _score(p: str) -> int:
        raw = distances.get(p)
        dist = int(raw) if raw is not None else None
        return _read_score(p, request, reuse, seed=p in seed_set, idf=idf, dist=dist)

    scored_read = sorted(
        (p for p in read if p not in modify),
        key=lambda p: (_score(p), -len(p), p),
        reverse=True,
    )
    kept_read: set[str] = set()
    for p in scored_read:
        if _score(p) <= 0 and not path_matches_tokens(p, reuse):
            continue
        kept_read.add(p)
        if len(kept_read) >= READ_CAP:
            break
    for p in list(read):
        if path_matches_tokens(p, reuse) or path_matches_tokens(p, winner):
            kept_read.add(p)

    out = {}
    for p in modify:
        out[p] = "modify"
    for p in kept_read:
        if p not in out:
            out[p] = "read"
    return out
