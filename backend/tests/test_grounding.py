"""Precision-tier grounding: tokenization, exact stem, no high-DF substring dumps."""

from __future__ import annotations

from app.planning.grounding import (
    extract_terms,
    ground_request,
    split_ident,
)
from app.planning.ledger import new_ledger


def test_camel_and_snake_split():
    parts = split_ident("useTeamStore")
    assert "useTeamStore" in parts
    assert "Team" in parts
    assert "Store" in parts
    snake = split_ident("chat_service")
    assert "chat" in snake
    assert "service" in snake


def test_team_alone_does_not_pull_every_team_file():
    indexed = {
        "src/stores/useTeamStore.ts",
        "src/pages/TeamInvitations.tsx",
        "src/pages/TeamSettings.tsx",
        "src/lib/team-api.ts",
        "src/components/NavMain.tsx",
    }
    ledger = new_ledger("add a team badge")
    result = ground_request(ledger, indexed=indexed, repo=None, project_id="")
    dumped = {p for p in result.all_paths() if "team" in p.lower() or "Team" in p}
    assert "src/pages/TeamSettings.tsx" not in dumped
    assert "src/lib/team-api.ts" not in dumped
    assert "src/pages/TeamInvitations.tsx" not in dumped
    assert len(dumped) <= 1


def test_stem_match_on_fake_indexed_set():
    indexed = {
        "internal/billing/worker.go",
        "internal/billing/service.go",
        "pkg/http/router.go",
    }
    ledger = new_ledger("Extend Worker and Service")
    result = ground_request(ledger, indexed=indexed, repo=None, project_id="")
    assert "internal/billing/worker.go" in result.tier0_paths
    assert "internal/billing/service.go" in result.tier0_paths
    assert "pkg/http/router.go" not in result.tier0_paths


def test_quoted_and_path_like_terms():
    indexed = {"src/components/NavMain.tsx", "src/stores/useTeamStore.ts"}
    terms = extract_terms(
        "prefer extending `useTeamStore` and src/components/NavMain.tsx",
        indexed,
    )
    assert any("useTeamStore" in x or "NavMain" in x for x in terms["quoted"] + terms["identifiers"] + terms["paths"])
    ledger = new_ledger("prefer extending `useTeamStore`")
    result = ground_request(ledger, indexed=indexed)
    assert "src/stores/useTeamStore.ts" in result.tier0_paths
