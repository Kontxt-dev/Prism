"""File cards: real evidence, never fake :1-1, overlap-based extend copy."""

from __future__ import annotations

from app.planning.file_cards import enrich_file_cards
from app.planning.ledger import change_entry, new_ledger


def test_overwrite_placeholder_evidence_and_extend_copy():
    ledger = new_ledger("extend useTeamStore invitations")
    ledger.upsert_change(
        "modify",
        change_entry(
            path="src/stores/useTeamStore.ts",
            why="",
            change="Adapt this file to the requested feature",
            evidence="src/stores/useTeamStore.ts:1-1",
        ),
    )
    ledger.progress["skeletons"] = [
        {
            "path": "src/stores/useTeamStore.ts",
            "text": "export function useTeamStore() { /* invitations */ }",
            "lines": "12-40",
        }
    ]
    enrich_file_cards(ledger)
    row = ledger.task_ledger["change_set"]["modify"][0]
    assert row["evidence"] == "src/stores/useTeamStore.ts:12-40"
    assert "1-1" not in row["evidence"]
    assert "extend" in (row.get("change") or "").lower() or "extend" in (row.get("why") or "").lower()
