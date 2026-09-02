"""Unit tests for planning verify/repair pass."""

from __future__ import annotations

from app.planning.ledger import create_entry, new_ledger, read_entry
from app.planning.planning_verify import (
    ensure_constraint_reads,
    repair_create_analogs,
    run_verify,
    strip_generated_paths,
    verify_contract_citations,
)


def test_repair_create_analogs_fills_pattern_from():
    indexed = {
        "src/components/MainNav.tsx",
        "src/components/NotificationBell.tsx",
        "src/stores/useAppStore.ts",
    }
    ledger = new_ledger("add notification bell component")
    ledger.upsert_change(
        "create",
        create_entry(path="src/components/NotificationBell.tsx", purpose="Bell UI"),
    )
    changed = repair_create_analogs(ledger, indexed)
    assert changed
    cs = ledger.task_ledger["change_set"]
    assert cs["create"][0]["pattern_from"] == "src/components/MainNav.tsx"


def test_ensure_constraint_reads_adds_style_analog():
    indexed = {"src/hooks/use-toast.ts", "src/components/MainNav.tsx"}
    ledger = new_ledger("reuse toast styling for notifications")
    ledger.progress["planning_brief"] = {"must_read_stems": ["toast"], "constraints": ["reuse toast styling"]}
    changed = ensure_constraint_reads(ledger, indexed)
    assert changed
    paths = {e["path"] for e in ledger.task_ledger["change_set"]["read"]}
    assert "src/hooks/use-toast.ts" in paths


def test_strip_generated_paths_moves_to_read():
    indexed = {"src/routes/+types/home.ts", "src/components/MainNav.tsx"}
    ledger = new_ledger("update nav")
    from app.planning.ledger import change_entry

    ledger.upsert_change("modify", change_entry(path="src/routes/+types/home.ts", why="types"))
    changed = strip_generated_paths(ledger)
    assert changed
    modify = [e["path"] for e in ledger.task_ledger["change_set"]["modify"]]
    read = [e["path"] for e in ledger.task_ledger["change_set"]["read"]]
    assert "src/routes/+types/home.ts" not in modify
    assert "src/routes/+types/home.ts" in read


def test_verify_contract_citations_flags_invented_path():
    indexed = {"src/components/MainNav.tsx"}
    text = "See `src/components/FakeWidget.tsx` for the pattern."
    errors = verify_contract_citations(text, indexed)
    assert any("FakeWidget" in e for e in errors)


def test_run_verify_combined():
    indexed = {
        "src/hooks/use-toast.ts",
        "src/components/MainNav.tsx",
        "src/features/Bell.tsx",
    }
    ledger = new_ledger("centralized bell with toast reuse")
    ledger.upsert_change("create", create_entry(path="src/features/Bell.tsx", purpose="Bell"))
    ledger.progress["planning_brief"] = {"must_read_stems": ["toast"]}
    ledger.progress["semantic_parse"] = {
        "decision_pattern": {
            "kind": "centralized_create",
            "surface_files": ["src/components/MainNav.tsx"],
            "wire_only_surfaces": True,
        }
    }
    run_verify(ledger, indexed)
    cs = ledger.task_ledger["change_set"]
    assert cs["create"][0].get("pattern_from")
    assert any(e["path"] == "src/hooks/use-toast.ts" for e in cs["read"])
