"""CREATE paths from sibling/convention analogs (never invent top-level folders)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.intelligence.test_paths import guess_mirror_test_paths, is_test_file
from app.planning.ledger import PlanningLedger, change_entry, create_entry

_SERVICE_RE = re.compile(r"(^|/)(services?|service)(/|$)", re.I)
_REPO_RE = re.compile(r"(^|/)(repositories?|repos?|store)(/|$)", re.I)
_ROUTE_RE = re.compile(r"(^|/)(api/)?(routes?|routers?|handlers|controllers)(/|$)", re.I)
_MODEL_RE = re.compile(r"(^|/)(models?|db/models|entities)(/|$)", re.I)
_SCHEMA_RE = re.compile(r"(^|/)(schemas?|types)(/|$)", re.I)
_UI_RE = re.compile(r"(^|/)(frontend|ui|components)/.+\.(tsx|jsx|vue)$", re.I)
_TS_API_RE = re.compile(r"(^|/)(lib/api\.ts|api\.ts|types\.ts)$", re.I)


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
    """Replace file stem, keep directory + suffix. e.g. chat_service.py -> notification_service.py."""
    src = Path(_norm(pattern_from))
    suffix = src.suffix or ".py"
    parent = str(src.parent).replace("\\", "/")
    if parent in {".", ""}:
        return f"{new_stem}{suffix}"
    return f"{parent}/{new_stem}{suffix}"


def pick_analog(indexed: set[str], matcher: re.Pattern[str]) -> str | None:
    hits = sorted(p for p in indexed if matcher.search(p) and not is_test_file(p))
    return hits[0] if hits else None


def propose_test_path(prod_path: str, indexed: set[str]) -> str | None:
    for candidate in guess_mirror_test_paths(prod_path):
        n = _norm(candidate)
        if n in indexed:
            return n
    guesses = guess_mirror_test_paths(prod_path)
    return _norm(guesses[0]) if guesses else None


def stem_from_feature(request: str, fallback: str = "feature") -> str:
    tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9]+", (request or "").lower())
    stop = {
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
    }
    kept = [t for t in tokens if t not in stop][:3]
    if not kept:
        return fallback
    return "_".join(kept)


def propose_creates(ledger: PlanningLedger, indexed: set[str]) -> list[dict[str, Any]]:
    """For missing layers, propose CREATE entries from analogs in this repo."""
    coverage = ledger.task_ledger.get("layer_coverage") or {}
    feature_stem = stem_from_feature(ledger.original_request)
    proposed: list[dict[str, Any]] = []
    existing_create = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("create") or []
    }

    def add(entry: dict[str, Any]) -> None:
        path = _norm(entry.get("path") or "")
        if not path or path in indexed or path in existing_create:
            return
        proposed.append(entry)
        existing_create.add(path)

    service_analog = pick_analog(indexed, _SERVICE_RE)
    repo_analog = pick_analog(indexed, _REPO_RE)
    route_analog = pick_analog(indexed, _ROUTE_RE)
    model_analog = pick_analog(indexed, _MODEL_RE)

    model_state = str((coverage.get("model") or {}).get("state") or "")
    if model_state == "missing" and model_analog:
        model_path = sibling_named(model_analog, feature_stem)
        add(
            create_entry(
                path=model_path,
                purpose="Domain model for the new feature",
                pattern_from=model_analog,
                what_goes_here="Model fields and relationships only. No API or worker I/O.",
            )
        )
        versions = sorted(
            p
            for p in indexed
            if "alembic/versions" in _norm(p) and p.endswith(".py") and not is_test_file(p)
        )
        if versions:
            analog_mig = versions[-1]
            parent = str(Path(analog_mig).parent).replace("\\", "/")
            add(
                create_entry(
                    path=f"{parent}/{feature_stem}.py",
                    purpose="Alembic migration for the new model",
                    pattern_from=analog_mig,
                    what_goes_here="Schema revision only. No application or worker logic.",
                    wired_from=[model_path],
                )
            )

    persist_state = str((coverage.get("persistence") or {}).get("state") or "")
    if persist_state == "missing" and repo_analog:
        add(
            create_entry(
                path=sibling_named(repo_analog, f"{feature_stem}_repository"),
                purpose="Persistence for the new feature",
                pattern_from=repo_analog,
                what_goes_here="Repository methods matching neighboring repositories.",
            )
        )

    service_state = str((coverage.get("service") or {}).get("state") or "")
    if service_state == "missing":
        if service_analog:
            add(
                create_entry(
                    path=sibling_named(service_analog, f"{feature_stem}_service"),
                    purpose="Application service for the new feature",
                    pattern_from=service_analog,
                    what_goes_here="Service orchestration only. Reuse existing logger/settings.",
                )
            )

    api_state = str((coverage.get("api") or {}).get("state") or "")
    if api_state == "missing" and route_analog:
        add(
            create_entry(
                path=sibling_named(route_analog, feature_stem),
                purpose="HTTP routes for the new feature",
                pattern_from=route_analog,
                what_goes_here="Route handlers. Register in the same router include as the analog.",
                wired_from=[route_analog],
            )
        )

    tests_state = str((coverage.get("tests") or {}).get("state") or "")
    if tests_state == "missing":
        modify_paths = [
            _norm(e.get("path") or "")
            for e in (ledger.task_ledger.get("change_set") or {}).get("modify") or []
        ]
        create_paths = [
            _norm(e.get("path") or "")
            for e in (ledger.task_ledger.get("change_set") or {}).get("create") or []
        ] + [_norm(e.get("path") or "") for e in proposed]
        prod = next((p for p in create_paths + modify_paths if p and not is_test_file(p)), "")
        if prod:
            test_path = propose_test_path(prod_path=prod, indexed=indexed)
            analog_test = next((p for p in indexed if is_test_file(p)), "")
            if test_path and test_path not in indexed:
                add(
                    create_entry(
                        path=test_path,
                        purpose=f"Tests mirroring {prod}",
                        pattern_from=analog_test or prod,
                        what_goes_here="Tests for the new behavior. Follow neighboring test style.",
                    )
                )

    return proposed


def propose_wires(ledger: PlanningLedger, indexed: set[str]) -> list[dict[str, Any]]:
    """WIRE the same router-include / app entry analog used by neighboring routes."""
    out: list[dict[str, Any]] = []
    existing = {
        _norm(e.get("path") or "")
        for e in (ledger.task_ledger.get("change_set") or {}).get("wire") or []
    }
    include = None
    for cand in ("backend/app/api/router.py", "backend/app/main.py", "app/main.py"):
        if cand in indexed:
            include = cand
            break
    if not include:
        include = pick_analog(indexed, re.compile(r"(^|/)(main\.py|api/router\.py)$"))
    creates = (ledger.task_ledger.get("change_set") or {}).get("create") or []
    route_creates = [e for e in creates if _ROUTE_RE.search(_norm(str(e.get("path") or "")))]
    if include and route_creates and include not in existing:
        paths = ", ".join(_norm(str(e.get("path") or "")) for e in route_creates[:4])
        out.append(
            change_entry(
                path=include,
                why=f"Register new route module(s): {paths}",
                change="Include the new router the same way neighboring route modules are included.",
            )
        )
    return out


def propose_layer_modifies(ledger: PlanningLedger, indexed: set[str]) -> list[dict[str, Any]]:
    """When UI/types are missing but an analog exists, MODIFY that analog (do not invent a new app)."""
    coverage = ledger.task_ledger.get("layer_coverage") or {}
    existing = ledger.change_set_paths()
    out: list[dict[str, Any]] = []

    def add(entry: dict[str, Any]) -> None:
        path = _norm(entry.get("path") or "")
        if not path or path not in indexed or path in existing:
            return
        out.append(entry)
        existing.add(path)

    if str((coverage.get("ui") or {}).get("state") or "") == "missing":
        analog = pick_analog(indexed, _UI_RE)
        if analog:
            add(
                change_entry(
                    path=analog,
                    why="User-visible analog already exists; fold the feature into this surface",
                    change="Expose the feature using the neighboring UI pattern. Do not add a new framework.",
                )
            )
    if str((coverage.get("types") or {}).get("state") or "") == "missing":
        analog = pick_analog(indexed, _TS_API_RE) or pick_analog(indexed, _SCHEMA_RE)
        if analog:
            add(
                change_entry(
                    path=analog,
                    why="Types/API client analog for a full-stack change",
                    change="Add types or client methods matching neighboring files.",
                )
            )
    return out


def no_analog_concern(layer: str, indexed: set[str]) -> dict[str, Any] | None:
    """If a layer is missing and no analog exists, that is a blocking question, not an invented path."""
    matchers = {
        "service": _SERVICE_RE,
        "persistence": _REPO_RE,
        "api": _ROUTE_RE,
        "model": _MODEL_RE,
        "types": _SCHEMA_RE,
    }
    matcher = matchers.get(layer)
    if matcher is None:
        return None
    if pick_analog(indexed, matcher):
        return None
    return {
        "id": f"place_{layer}",
        "concern": f"{layer} placement",
        "splits_designs": True,
        "why_blocking": f"This repo has no existing {layer} analog to clone a path from.",
        "layer": layer,
    }
