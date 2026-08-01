"""Anchor expansion unit tests."""

from __future__ import annotations

from app.control.anchors import anchor_expansion_queries, ensure_anchor_pack_slots


def test_anchor_expansion_queries_include_test_and_config() -> None:
    qs = anchor_expansion_queries("add review diff endpoint", ["backend/app/api/routes/gpt.py"])
    labels = {lab for lab, _ in qs}
    assert "anchor_test" in labels
    assert "anchor_config" in labels


def test_placement_expansions_for_webhook_query() -> None:
    from app.control.anchors import placement_expansion_queries

    qs = placement_expansion_queries("Add Slack PagerDuty webhook alerts")
    assert qs
    assert any("webhook" in sq.lower() or "slack" in sq.lower() for _, sq in qs)
    labels = {lab for lab, _ in anchor_expansion_queries("Add Slack webhook", [])}
    assert any(lab.startswith("anchor_placement") for lab in labels)


def test_ensure_anchor_pack_slots_forces_test() -> None:
    pack = {
        "primary_evidence": [{"file_path": "backend/app/foo.py", "chunk_text": "x"}],
        "related_evidence": [{"file_path": "backend/tests/test_foo.py", "chunk_text": "y"}],
        "definitions": [],
    }
    out = ensure_anchor_pack_slots(pack)
    prim = out["primary_evidence"]
    assert any("test" in str(p.get("file_path", "")).lower() for p in prim)
    assert (out.get("coverage") or {}).get("forced_anchor_slots", 0) >= 1
