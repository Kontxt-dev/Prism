"""Reranker orderings must survive the score-ordered stages that follow them."""

from __future__ import annotations

from app.intelligence.retrieval import candidate_key, diversify_hits
from app.intelligence.services import _reorder_by_keys


def _rows(n: int) -> list[dict]:
    return [
        {
            "hit_id": f"h{i}",
            "symbol_id": f"s{i}",
            "qualified_name": f"Sym{i}",
            "file_path": f"pkg/mod{i}.py",
            "score": 1.0 - (i * 0.01),
        }
        for i in range(n)
    ]


def test_rerank_order_survives_diversify_hits():
    fused = _rows(40)
    shortlist = fused[:40]
    order = ["h30", "h7", "h0"]
    relevance = {"h30": 0.95, "h7": 0.80, "h0": 0.42}

    reranked = _reorder_by_keys(
        fused, shortlist, order, tag="voyage_rerank", relevance=relevance
    )
    final = diversify_hits(reranked, limit=5, reserved_pins=0)

    assert [r["hit_id"] for r in final[:3]] == ["h30", "h7", "h0"]


def test_reorder_without_relevance_leaves_scores_untouched():
    fused = _rows(5)
    reranked = _reorder_by_keys(fused, fused[:5], ["h3", "h1"], tag="listwise")
    assert [r["hit_id"] for r in reranked] == ["h3", "h1", "h0", "h2", "h4"]
    assert reranked[0]["score"] == fused[3]["score"]


def test_reranked_rows_outrank_the_shortlist_tail():
    fused = _rows(10)
    reranked = _reorder_by_keys(
        fused, fused[:10], ["h9"], tag="voyage_rerank", relevance={"h9": 0.1}
    )
    assert reranked[0]["hit_id"] == "h9"
    assert all(reranked[0]["score"] > r["score"] for r in reranked[1:])


def test_rows_without_ids_are_not_collapsed():
    rows = [
        {"qualified_name": "A", "file_path": "a.py", "score": 0.9},
        {"qualified_name": "B", "file_path": "b.py", "score": 0.8},
        {"qualified_name": "C", "file_path": "c.py", "score": 0.7},
    ]
    keys = [candidate_key(r, i) for i, r in enumerate(rows)]
    assert len(set(keys)) == 3

    reranked = _reorder_by_keys(
        rows, rows, [keys[2], keys[0]], tag="voyage_rerank", relevance={keys[2]: 0.9, keys[0]: 0.5}
    )
    assert len(reranked) == 3
    assert [r["qualified_name"] for r in reranked] == ["C", "A", "B"]


def test_voyage_score_is_recorded_for_diagnostics():
    fused = _rows(3)
    reranked = _reorder_by_keys(
        fused, fused[:3], ["h2"], tag="voyage_rerank", relevance={"h2": 0.77}
    )
    assert reranked[0]["voyage_rerank_score"] == 0.77
    assert "voyage_rerank" in reranked[0]["match_channels"]
