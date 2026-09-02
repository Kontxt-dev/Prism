"""Tests for normalize_change_set and semantic_parse enforcement."""

from __future__ import annotations

from app.planning.ledger import PlanningLedger, change_entry, new_ledger
from app.planning.normalize_change_set import normalize_change_set
from app.planning.semantic_parse import apply_semantic_parse


def test_exclude_paths_demoted_from_modify():
    ledger = new_ledger("add label to connector pages")
    ledger.progress["indexed_paths"] = [
        "src/components/ui/Label.tsx",
        "src/stores/useTeamStore.ts",
    ]
    indexed = set(ledger.progress["indexed_paths"])
    apply_semantic_parse(
        ledger,
        {
            "semantic_parse": {
                "grounding": {"exclude_paths": ["src/components/ui/Label.tsx"]},
            }
        },
    )
    ledger.upsert_change("modify", change_entry(path="src/components/ui/Label.tsx"))
    ledger.upsert_change("modify", change_entry(path="src/stores/useTeamStore.ts"))
    normalize_change_set(ledger, indexed)
    cs = ledger.task_ledger["change_set"]
    modify = {e["path"] for e in cs["modify"]}
    read = {e["path"] for e in cs["read"]}
    assert "src/components/ui/Label.tsx" not in modify
    assert "src/components/ui/Label.tsx" in read
    assert "src/stores/useTeamStore.ts" in modify


def test_centralized_wire_only_surfaces():
    ledger = new_ledger("sync label on every connector page")
    paths = [
        "src/routes/connector/Amazon.tsx",
        "src/components/connector/LastSynced.tsx",
    ]
    ledger.progress["indexed_paths"] = paths
    indexed = set(paths)
    apply_semantic_parse(
        ledger,
        {
            "semantic_parse": {
                "decision_pattern": {
                    "kind": "centralized_create",
                    "surface_files": ["src/routes/connector/Amazon.tsx"],
                    "wire_only_surfaces": True,
                }
            }
        },
    )
    ledger.task_ledger["winning_design"] = {
        "name": "Centralized",
        "files": ["src/components/connector/LastSynced.tsx"],
    }
    ledger.upsert_change("modify", change_entry(path="src/routes/connector/Amazon.tsx"))
    normalize_change_set(ledger, indexed)
    cs = ledger.task_ledger["change_set"]
    modify = {e["path"] for e in cs["modify"]}
    wire = {e["path"] for e in cs["wire"]}
    assert "src/routes/connector/Amazon.tsx" not in modify
    assert "src/routes/connector/Amazon.tsx" in wire
