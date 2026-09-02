"""Fingerprint the indexed tree so layer audit matches the stack (SPA vs fullstack)."""

from __future__ import annotations

from typing import Any

from app.intelligence.artifact_cache import get_repo_map_cache, set_repo_map_cache
from app.intelligence.test_paths import is_test_file
from app.planning.analog_paths import indexed_path_set
from app.planning.ledger import PlanningLedger

_SPA_EXT = (".tsx", ".jsx", ".vue")
_PY_MODEL_HINTS = ("/db/models", "/models/", "/entities/")
_PY_SERVICE_HINTS = ("/services/", "/service/")
_PY_API_HINTS = ("/api/routes", "/api/routers", "/routers/")


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").strip().lstrip("./")


def _generation(repo: Any, project_id: str) -> int:
    if repo is not None and hasattr(repo, "get_last_index_generation"):
        try:
            return int(repo.get_last_index_generation(project_id) or 0)
        except Exception:
            return 0
    return 0


def fingerprint_paths(indexed: set[str] | list[str]) -> dict[str, Any]:
    """Detect kind/UI/state/tests from indexed paths only. No extra LLM."""
    paths = {_norm(p) for p in indexed if _norm(p)}
    lower = {p.lower() for p in paths}
    ui_files = [p for p in lower if p.endswith(_SPA_EXT)]
    py_files = [p for p in lower if p.endswith(".py")]
    has_models = any(
        p.endswith(".py") and any(h in p for h in _PY_MODEL_HINTS) for p in lower
    )
    has_services = any(p.endswith(".py") and any(h in p for h in _PY_SERVICE_HINTS) for p in lower)
    has_api_routes = any(p.endswith(".py") and any(h in p for h in _PY_API_HINTS) for p in lower)

    test_hits = [p for p in paths if is_test_file(p)]
    pytest_like = any(is_test_file(p) and (p.endswith(".py") or "/tests/" in p.lower()) for p in test_hits)
    jest_like = any(".test." in p.lower() or ".spec." in p.lower() or "/__tests__/" in p.lower() for p in test_hits)
    if not test_hits:
        test_convention = "none"
    elif pytest_like and jest_like:
        test_convention = "mixed"
    elif jest_like and not pytest_like:
        test_convention = "jest_sidecar"
    else:
        test_convention = "pytest"

    if any("next.config" in p or "/app/page." in p or p.endswith("/app/layout.tsx") for p in lower):
        ui = "next"
    elif any(p.endswith(".vue") for p in lower):
        ui = "vue"
    elif ui_files and any("/routes/" in p or "react-router" in p for p in lower):
        ui = "react-router"
    elif ui_files:
        ui = "react" if not has_models else "react"
    else:
        ui = "none"

    if any("/stores/" in p or "/store/" in p for p in lower) or any(
        "usestore" in p.replace("_", "").replace("-", "") and p.endswith((".ts", ".js", ".tsx"))
        for p in lower
    ):
        if any("zustand" in p for p in lower) or any("usestore" in p.replace("-", "") for p in lower):
            state = "zustand"
        elif any("redux" in p for p in lower):
            state = "redux"
        elif any("pinia" in p for p in lower):
            state = "pinia"
        else:
            state = "unknown"
    else:
        state = "none"

    if ui_files and not has_models and not has_services and len(ui_files) >= max(1, len(py_files)):
        kind = "spa"
    elif (has_models or has_services or has_api_routes) and ui_files:
        kind = "fullstack"
    elif has_api_routes or has_services:
        kind = "api_service"
    elif py_files and not ui_files:
        kind = "library"
    else:
        kind = "unknown"

    return {
        "kind": kind,
        "ui": ui,
        "state": state,
        "test_convention": test_convention,
        "has_models": has_models,
        "has_services": has_services,
        "has_api_routes": has_api_routes,
    }


def attach_repo_profile(
    ledger: PlanningLedger,
    *,
    project_id: str,
    indexed: set[str],
    repo: Any | None = None,
) -> dict[str, Any]:
    """Cache fingerprint by project_id + index generation (same keying as graph adjacency)."""
    generation = _generation(repo, project_id)
    cached = get_repo_map_cache(project_id, generation)
    if isinstance(cached, dict) and cached.get("kind"):
        profile = cached
    else:
        profile = fingerprint_paths(indexed)
        set_repo_map_cache(project_id, generation, profile)
    ledger.progress["repo_profile"] = profile
    return profile


def profile_from_ledger(ledger: PlanningLedger, indexed: set[str] | None = None) -> dict[str, Any]:
    existing = ledger.progress.get("repo_profile")
    if isinstance(existing, dict) and existing.get("kind"):
        return existing
    return fingerprint_paths(indexed or set())


def repo_profile_decided_axes(profile: dict[str, Any] | None) -> set[str]:
    """Axes the repo fingerprint already resolves — do not ask again."""
    if not isinstance(profile, dict):
        return set()
    out: set[str] = set()
    kind = str(profile.get("kind") or "")
    ui = str(profile.get("ui") or "")
    state = str(profile.get("state") or "")
    tests = str(profile.get("test_convention") or "")
    if kind == "spa":
        out.add("persist")
    if kind in {"api_service", "library"} or ui == "none":
        out.add("display_surface")
    if tests == "none":
        out.add("extend_vs_create")  # often "do you want tests"
    if state not in {"", "none"}:
        out.add("state_owner")
    if ui in {"next", "react-router", "react", "vue"}:
        out.add("blast_radius")
    return out


def indexed_from_repo(repo: Any, project_id: str) -> set[str]:
    if repo is None or not hasattr(repo, "list_files"):
        return set()
    try:
        return indexed_path_set(repo.list_files(project_id))
    except Exception:
        return set()
