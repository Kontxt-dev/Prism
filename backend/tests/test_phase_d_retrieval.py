"""Phase D retrieval unit tests."""

from __future__ import annotations

from app.intelligence.query_classify import QueryClass, classify_query
from app.intelligence.retrieval import diversify_hits, feature_rerank, weighted_rrf_merge
from app.intelligence.query_classify import QueryClassification


def test_weighted_rrf_prefers_multi_channel_agreement():
    a = {"symbol_id": "a", "qualified_name": "A", "file_path": "a.py", "start_line": 1, "end_line": 1}
    b = {"symbol_id": "b", "qualified_name": "B", "file_path": "b.py", "start_line": 1, "end_line": 1}
    fused = weighted_rrf_merge(
        {
            "exact": [a],
            "lexical": [b, a],
            "sparse": [a],
        },
        weights={"exact": 2.0, "lexical": 1.0, "sparse": 1.2},
        limit=2,
    )
    assert fused[0]["symbol_id"] == "a"
    assert "exact" in fused[0]["match_channels"]


def test_diversify_caps_per_file():
    rows = [
        {
            "symbol_id": f"s{i}",
            "qualified_name": f"S{i}",
            "file_path": "same.py",
            "start_line": i,
            "end_line": i,
            "score": 10 - i,
        }
        for i in range(6)
    ]
    rows.append(
        {
            "symbol_id": "other",
            "qualified_name": "Other",
            "file_path": "other.py",
            "start_line": 1,
            "end_line": 1,
            "score": 5,
        }
    )
    out = diversify_hits(rows, limit=5, max_per_file=2)
    same_count = sum(1 for r in out if r["file_path"] == "same.py")
    assert same_count <= 2
    assert any(r["symbol_id"] == "other" for r in out)


def test_feature_rerank_boosts_exact_identifier():
    classification = QueryClassification(
        query_class=QueryClass.IDENTIFIER,
        confidence=0.9,
        weights={},
        identifiers=("retry_payment",),
        paths=(),
    )
    rows = [
        {
            "symbol_id": "1",
            "qualified_name": "other",
            "name": "other",
            "file_path": "a.py",
            "score": 1.0,
        },
        {
            "symbol_id": "2",
            "qualified_name": "retry_payment",
            "name": "retry_payment",
            "file_path": "b.py",
            "score": 0.5,
        },
    ]
    out = feature_rerank(rows, query="retry_payment", classification=classification)
    assert out[0]["symbol_id"] == "2"


def test_classify_stack_and_identifier():
    assert classify_query("UserService.login").query_class == QueryClass.IDENTIFIER
    assert (
        classify_query('File "app/service.py", line 8, in login').query_class
        == QueryClass.STACK_TRACE
    )
