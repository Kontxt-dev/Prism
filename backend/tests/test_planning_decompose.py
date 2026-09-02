"""Unit tests for planning brief decomposition."""

from __future__ import annotations

from app.planning.ledger import new_ledger
from app.planning.planning_decompose import (
    PlanningBrief,
    build_planning_brief_heuristic,
    merged_assemble_query,
)
from app.planning.repo_profile import fingerprint_paths, repo_profile_decided_axes


def test_heuristic_brief_forbids_display_when_path_named():
    indexed = {
        "src/components/MainNav.tsx",
        "src/stores/useAppStore.ts",
        "src/layouts/AppShell.tsx",
    }
    ledger = new_ledger(
        "add notifications in sidebar; prefer extending `src/components/MainNav.tsx` and useAppStore"
    )
    profile = fingerprint_paths(indexed)
    brief = build_planning_brief_heuristic(ledger, indexed=indexed, profile=profile)
    assert "display_surface" in brief.forbidden_axes
    assert brief.search_queries
    assert all("notification" in q.lower() or "sidebar" in q.lower() or "MainNav" in q for q in brief.search_queries)


def test_repo_profile_decided_axes_spa():
    profile = {"kind": "spa", "ui": "react", "state": "zustand", "test_convention": "vitest"}
    axes = repo_profile_decided_axes(profile)
    assert "persist" in axes
    assert "state_owner" in axes
    assert "blast_radius" in axes


def test_clear_stale_retrieval_on_generation_change():
    from app.planning.planning_tools import clear_stale_retrieval_if_needed

    ledger = new_ledger("extend billing")
    ledger.progress["tool_search"] = {"symbols": [{"file_path": "a.py"}]}
    ledger.progress["retrieval_cache_key"] = "proj:1"

    class Repo:
        def get_last_index_generation(self, project_id: str, source_stream: str = "default") -> int:
            return 2

    clear_stale_retrieval_if_needed(ledger, "proj", Repo())
    assert "tool_search" not in ledger.progress
    assert ledger.progress["retrieval_cache_key"] == "proj:2"


def test_merged_assemble_query_includes_brief_seeds():
    ledger = new_ledger("extend billing module")
    ledger.progress["planning_brief"] = PlanningBrief(
        goal="extend billing",
        search_queries=["billing handler", "invoice flow"],
    ).to_dict()
    q = merged_assemble_query(ledger)
    assert "billing" in q.lower()
    assert "invoice" in q.lower() or "handler" in q.lower()
