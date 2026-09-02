"""CREATE paths from sibling/convention analogs (never invent top-level folders)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file
from app.planning.grounding import compact as compact_ident, distinctive_tokens, extract_terms
from app.planning.ledger import PlanningLedger, change_entry, create_entry

_GENERIC_PARENTS = frozenset(
    {"src", "lib", "pkg", "cmd", "frontend", "backend", "app", "apps", "packages", "internal"}
)
_BARREL_STEMS = frozenset({"router", "index", "main", "__init__", "mod", "app", "server"})


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip().lstrip("./")


def indexed_path_set(files: list[str] | set[str] | list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for item in files:
        if isinstance(item, dict):
            out.add(_norm(str(item.get("path") or item.get("file_path") or "")))
        else:
            out.add(_norm(str(item)))
    return {p for p in out if p}


def sibling_named(pattern_from: str, new_stem: str) -> str:
    """Replace file stem, keep directory + suffix. Never invent a default language suffix."""
    src = Path(_norm(pattern_from))
    suffix = src.suffix
    parent = str(src.parent).replace("\\", "/")
    if parent in {".", ""}:
        return f"{new_stem}{suffix}"
    return f"{parent}/{new_stem}{suffix}"


def analog_score(path: str, *, request: str = "", must_reuse: list[str] | None = None) -> int:
    from app.planning.grounding import compact as compact_ident, distinctive_tokens, is_high_df_token

    stem_c = compact_ident(Path(_norm(path)).stem)
    score = 0
    for t in distinctive_tokens(request or ""):
        if is_high_df_token(t) or len(t) < 3:
            continue
        tc = compact_ident(t)
        if not tc:
            continue
        if tc == stem_c or (len(tc) >= 4 and tc in stem_c):
            score += 3
    for tok in must_reuse or []:
        t = compact_ident(str(tok))
        if t and len(t) >= 3 and (t == stem_c or t in stem_c):
            score += 10
    name = Path(_norm(path)).stem.lower()
    if name in {"types", "utils", "index", "constants"}:
        score -= 20
    return score


def propose_test_path(prod_path: str, indexed: set[str]) -> str | None:
    for candidate in guess_mirror_test_paths(prod_path):
        n = _norm(candidate)
        if n in indexed:
            return n
    guesses = guess_mirror_test_paths(prod_path)
    return _norm(guesses[0]) if guesses else None


def stem_from_feature(request: str, fallback: str = "feature") -> str:
    from app.planning.grounding import distinctive_tokens, is_high_df_token

    kept = [t.lower() for t in distinctive_tokens(request or "") if not is_high_df_token(t)]
    if not kept:
        return fallback
    return kept[0]


def _reuse_from_ledger(ledger: PlanningLedger) -> list[str]:
    cons = ledger.progress.get("constraints") or {}
    return [str(x) for x in (cons.get("must_reuse") or []) if x]


def _role_suffix(stem: str) -> str | None:
    raw = (stem or "").strip()
    if "_" in raw:
        return raw.rsplit("_", 1)[-1].lower()
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[0-9]+", raw)
    if len(parts) >= 2:
        return parts[-1].lower()
    return None


def _new_stem_from_analog(analog_path: str, concept: str) -> str:
    analog_stem = Path(_norm(analog_path)).stem
    role = _role_suffix(analog_stem)
    if role and "_" in analog_stem:
        return f"{concept}_{role}"
    if role and analog_stem[:1].isupper():
        return f"{concept[:1].upper() + concept[1:]}{role[:1].upper() + role[1:]}"
    return concept


CREATE_DIR_CAP = 4


def _anchor_paths(ledger: PlanningLedger) -> list[str]:
    cs = ledger.task_ledger.get("change_set") or {}
    out: list[str] = []
    for bucket in ("modify", "wire"):
        for entry in cs.get(bucket) or []:
            n = _norm(str(entry.get("path") or ""))
            if n:
                out.append(n)
    for raw in ledger.progress.get("grounded_paths") or []:
        n = _norm(str(raw))
        if n:
            out.append(n)
    for seed in ledger.progress.get("seeds") or []:
        n = _norm(str(seed.get("path") or seed.get("file_path") or ""))
        if n:
            out.append(n)
    wd = ledger.task_ledger.get("winning_design") or {}
    if isinstance(wd, dict):
        out.extend(_norm(str(p)) for p in (wd.get("files") or []) if p)
    return list(dict.fromkeys(p for p in out if p))


def _create_envelope(ledger: PlanningLedger, indexed: set[str]) -> set[str]:
    from collections import Counter

    from app.planning.grounding import package_envelope

    env = package_envelope(_anchor_paths(ledger))
    if env:
        return env
    tops = Counter(p.split("/")[0] for p in indexed if "/" in p)
    if not tops:
        return set()
    return {tops.most_common(1)[0][0]}


def _in_envelope(path: str, envelope: set[str]) -> bool:
    if not envelope:
        return True
    top = _norm(path).split("/")[0] if "/" in _norm(path) else ""
    return top in envelope


def _domain_of(path: str, ledger: PlanningLedger) -> str:
    domains = ledger.progress.get("file_domains") or {}
    hit = str(domains.get(_norm(path)) or "").lower()
    if hit:
        return hit
    parent_parts = [x.lower() for x in str(Path(_norm(path)).parent).replace("\\", "/").split("/") if x]
    suffix = Path(_norm(path)).suffix.lower()
    if "api" in parent_parts or ("routes" in parent_parts and suffix not in {".tsx", ".jsx", ".vue"}):
        return "api"
    return ""


def propose_creates(ledger: PlanningLedger, indexed: set[str]) -> list[dict[str, Any]]:
    """CREATE siblings of ranked analogs inside the package envelope. Never invent folders."""
    from app.planning.constraints import is_types_trap, parse_constraints

    feature_stem = stem_from_feature(ledger.original_request)
    proposed: list[dict[str, Any]] = []
    existing_create = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("create") or []
    }
    request = ledger.original_request or ""
    must_reuse = _reuse_from_ledger(ledger)
    intent = ledger.task_ledger.get("intent") or {}
    change_type = str(intent.get("change_type") or "new_feature")
    constraints = parse_constraints(ledger)
    envelope = _create_envelope(ledger, indexed)
    anchors = _anchor_paths(ledger)
    anchor_parents = {str(Path(p).parent).replace("\\", "/") for p in anchors}
    anchor_grands = {str(Path(p).parent.parent).replace("\\", "/") for p in anchors}

    def add(entry: dict[str, Any]) -> None:
        path = _norm(entry.get("path") or "")
        if not path or path in indexed or path in existing_create:
            return
        parent = str(Path(path).parent).replace("\\", "/")
        if parent not in {".", ""} and not any(
            _norm(p).startswith(parent + "/") or str(Path(_norm(p)).parent).replace("\\", "/") == parent
            for p in indexed
        ):
            return
        proposed.append(entry)
        existing_create.add(path)

    for tok in distinctive_tokens(request) + list(extract_terms(request, indexed).get("identifiers") or []):
        want = compact_ident(tok)
        if len(want) < 3:
            continue
        if any(
            want == compact_ident(Path(_norm(p)).stem)
            for p in indexed
            if not is_test_file(p)
        ):
            return proposed

    if change_type in {"fix", "refactor"}:
        return proposed
    blob = (request or "").lower()
    sp = ledger.progress.get("semantic_parse") or {}
    dp = sp.get("decision_pattern") if isinstance(sp, dict) else {}
    if isinstance(dp, dict) and dp.get("kind") == "extend_existing":
        return proposed

    clusters: dict[tuple[str, str], list[str]] = {}
    for path in indexed:
        n = _norm(path)
        if is_test_file(n) or not _in_envelope(n, envelope):
            continue
        stem = Path(n).stem
        parent = str(Path(n).parent).replace("\\", "/")
        role = _role_suffix(stem)
        if not role:
            parent_name = Path(parent).name.lower()
            if parent_name and parent_name not in _GENERIC_PARENTS:
                role = parent_name
        if not role:
            continue
        clusters.setdefault((parent, role), []).append(n)

    ranked: list[tuple[int, int, str]] = []
    for (_parent, _role), files in clusters.items():
        analog = max(files, key=lambda p: (analog_score(p, request=request, must_reuse=must_reuse), -len(p), p))
        if is_types_trap(analog):
            continue
        if constraints.no_new_api and _domain_of(analog, ledger) == "api":
            continue
        score = analog_score(analog, request=request, must_reuse=must_reuse)
        parent_s = str(Path(analog).parent).replace("\\", "/")
        grand_s = str(Path(analog).parent.parent).replace("\\", "/")
        prox = 0
        if parent_s in anchor_parents:
            prox = 2
        elif grand_s in anchor_grands:
            prox = 1
        ranked.append((score, prox, analog))
    ranked.sort(key=lambda row: (-row[0], -row[1], row[2]))
    for _score, _prox, analog in ranked[:CREATE_DIR_CAP]:
        new_stem = _new_stem_from_analog(analog, feature_stem)
        add(
            create_entry(
                path=sibling_named(analog, new_stem),
                purpose=f"Sibling of `{analog}` for the requested feature",
                pattern_from=analog,
                what_goes_here="Follow neighboring file structure, naming, and imports.",
            )
        )

    mig_dirs = sorted(
        {
            str(Path(_norm(p)).parent).replace("\\", "/")
            for p in indexed
            if not is_test_file(p)
            and _in_envelope(p, envelope)
            and (
                "/versions/" in _norm(p).lower()
                or "/migrations/" in _norm(p).lower()
                or Path(_norm(p)).parent.name.lower() in {"versions", "migrations"}
            )
        }
    )
    for parent in mig_dirs:
        versions = sorted(p for p in indexed if str(Path(_norm(p)).parent).replace("\\", "/") == parent and not is_test_file(p))
        if not versions:
            continue
        analog_mig = versions[-1]
        add(
            create_entry(
                path=f"{parent}/{feature_stem}{Path(analog_mig).suffix}",
                purpose="Schema revision for the new analog",
                pattern_from=analog_mig,
                what_goes_here="Schema revision only. Follow neighboring migration style.",
            )
        )

    indexed_tests = [p for p in indexed if is_test_file(p)]
    convention = str((ledger.progress.get("repo_profile") or {}).get("test_convention") or "")
    if convention != "none" and indexed_tests:
        modify_paths = [
            _norm(e.get("path") or "")
            for e in (ledger.task_ledger.get("change_set") or {}).get("modify") or []
        ]
        create_paths = [
            _norm(e.get("path") or "")
            for e in (ledger.task_ledger.get("change_set") or {}).get("create") or []
        ] + [_norm(e.get("path") or "") for e in proposed]
        prod = next((p for p in modify_paths if p and not is_test_file(p)), "")
        if not prod:
            prod = next((p for p in create_paths if p and not is_test_file(p)), "")
        analog_test = max(
            indexed_tests,
            key=lambda p: (analog_score(p, request=request, must_reuse=must_reuse), -len(p), p),
        )
        if prod and analog_test and analog_test in indexed and is_test_file(analog_test):
            analog_stem = Path(analog_test).stem
            if analog_stem.startswith("test_"):
                new_test_stem = f"test_{feature_stem}"
            elif analog_stem.endswith("_test"):
                new_test_stem = f"{feature_stem}_test"
            else:
                new_test_stem = f"test_{feature_stem}"
            test_path = sibling_named(analog_test, new_test_stem)
            if test_path and test_path not in indexed and not is_test_file(prod):
                add(
                    create_entry(
                        path=test_path,
                        purpose=f"Tests mirroring {prod}",
                        pattern_from=analog_test,
                        what_goes_here="Tests for the new behavior. Follow neighboring test style.",
                    )
                )

    return proposed


def _reverse_importers(
    analog: str,
    *,
    indexed: set[str],
    repo: Any | None,
    project_id: str,
) -> list[str]:
    from app.planning.blast_radius import load_adjacency, _symbol_path, _norm as br_norm

    _ = br_norm
    out: list[str] = []
    if repo is None or not project_id:
        return out
    analog_n = _norm(analog)
    sids: list[str] = []
    if hasattr(repo, "list_symbols_in_file"):
        try:
            for row in repo.list_symbols_in_file(project_id, analog_n, limit=40) or []:
                sid = str(row.get("symbol_id") or "")
                if sid:
                    sids.append(sid)
        except Exception:
            sids = []
    if not sids and hasattr(repo, "symbols") and isinstance(repo.symbols, dict):
        for sid, row in repo.symbols.items():
            if _norm(str(row.get("file_path") or "")) == analog_n:
                sids.append(str(row.get("symbol_id") or sid))
    if not sids:
        return out
    _fwd, rev = load_adjacency(repo, project_id)
    seen: set[str] = set()
    for sid in sids:
        for nb in rev.get(sid, []) or []:
            path, _name = _symbol_path(repo, project_id, nb)
            n = _norm(path)
            if n and n in indexed and n != analog_n and n not in seen:
                seen.add(n)
                out.append(n)
    return out


def _parent_aggregator(analog: str, indexed: set[str]) -> list[str]:
    analog_n = _norm(analog)
    parent = Path(analog_n).parent
    grand = parent.parent
    parent_s = str(parent).replace("\\", "/")
    grand_s = str(grand).replace("\\", "/")
    hits: list[str] = []
    for p in indexed:
        n = _norm(p)
        if not n or n == analog_n or is_test_file(n):
            continue
        pth = Path(n)
        pdir = str(pth.parent).replace("\\", "/")
        stem = pth.stem.lower()
        if pdir == parent_s and stem in {"index", "__init__", "mod"}:
            hits.append(n)
            continue
        if grand_s not in {".", ""} and pdir == grand_s and stem in _BARREL_STEMS:
            hits.append(n)
    return list(dict.fromkeys(hits))


def propose_wires(
    ledger: PlanningLedger,
    indexed: set[str],
    *,
    repo: Any | None = None,
    project_id: str = "",
) -> list[dict[str, Any]]:
    """WIRE files that already import the CREATE analog (reverse graph)."""
    out: list[dict[str, Any]] = []
    existing = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("wire") or []
    }
    creates = (ledger.task_ledger.get("change_set") or {}).get("create") or []
    if not creates:
        return out
    for entry in creates:
        analog = _norm(str(entry.get("pattern_from") or ""))
        if not analog or analog not in indexed:
            continue
        importers = _reverse_importers(analog, indexed=indexed, repo=repo, project_id=project_id)
        if not importers:
            importers = _parent_aggregator(analog, indexed)
        for include in importers:
            if include in existing:
                continue
            out.append(
                change_entry(
                    path=include,
                    why=f"Already imports analog `{analog}`",
                    change="Keep registration/import in sync with the new sibling module.",
                )
            )
            existing.add(include)
    return out
