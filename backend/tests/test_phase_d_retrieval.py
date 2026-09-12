"""Phase D retrieval unit tests."""

from __future__ import annotations

from app.intelligence.query_classify import QueryClass, QueryClassification, classify_query
from app.intelligence.retrieval import (
    adaptive_channel_weights,
    diversify_hits,
    feature_rerank,
    weighted_rrf_merge,
)
from app.intelligence.obligation_planner import plan_obligations, _split_or_entities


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


def test_adaptive_rrf_boosts_sparse_for_rare_terms():
    base = {"exact": 1.0, "dense": 1.0, "sparse": 1.0, "bm25": 1.0}
    rare_idf = {"InstagramHistoricalWorkflow": 4.5, "AppsFlyer": 4.2}
    out = adaptive_channel_weights(
        "InstagramHistoricalWorkflow AppsFlyer semantic view",
        base,
        rare_idf,
        high_idf=3.0,
        low_idf=2.0,
    )
    assert out["sparse"] > base["sparse"]
    assert out["dense"] < base["dense"]


def test_adaptive_rrf_boosts_dense_for_common_terms():
    base = {"exact": 1.0, "dense": 1.0, "sparse": 1.0}
    common_idf = {"how": 1.0, "does": 1.1, "the": 1.0, "sync": 1.2, "workflow": 1.15, "work": 1.2}
    out = adaptive_channel_weights(
        "how does the sync workflow work",
        base,
        common_idf,
        high_idf=3.0,
        low_idf=2.0,
    )
    assert out["dense"] > base["dense"]


def test_code_role_boost_prefers_shared_activity():
    classification = QueryClassification(
        query_class=QueryClass.FEATURE,
        confidence=0.8,
        weights={},
        identifiers=(),
        paths=(),
    )
    rows = [
        {
            "symbol_id": "w",
            "qualified_name": "run_appsflyer_worker",
            "name": "run_appsflyer_worker",
            "kind": "function",
            "file_path": "app/temporal/worker.py",
            "score": 1.0,
        },
        {
            "symbol_id": "a",
            "qualified_name": "create_semantic_view_activity",
            "name": "create_semantic_view_activity",
            "kind": "function",
            "file_path": "app/temporal/shared_activities.py",
            "score": 0.8,
        },
    ]
    out = feature_rerank(
        rows,
        query="After sync which shared activity rebuilds semantic view",
        classification=classification,
    )
    assert out[0]["symbol_id"] == "a"


def test_split_or_entities_from_query():
    entities = _split_or_entities(
        "After Instagram or AppsFlyer sync finishes, which activity rebuilds semantic view?"
    )
    assert "Instagram" in entities
    assert "AppsFlyer" in entities


def test_plan_obligations_or_split():
    plan = plan_obligations(
        "After Instagram or AppsFlyer sync finishes, which activity rebuilds semantic view?"
    )
    assert len(plan.obligations) >= 2
    terms = {t.lower() for o in plan.obligations for t in o.search_terms}
    assert "instagram" in terms
    assert "appsflyer" in terms


def test_entrypoint_boost_suppressed_with_literals():
    classification = QueryClassification(
        query_class=QueryClass.FEATURE,
        confidence=0.7,
        weights={},
        identifiers=("useAiChat",),
        paths=(),
    )
    rows = [
        {
            "symbol_id": "other",
            "name": "helper",
            "kind": "function",
            "file_path": "src/helpers.ts",
            "score": 1.0,
            "chunk_text": "export function helper() {}",
        },
        {
            "symbol_id": "app",
            "name": "App",
            "kind": "function",
            "file_path": "src/App.tsx",
            "score": 1.0,
            "chunk_text": "export function App() {}",
        },
    ]
    with_lit = feature_rerank(
        rows, query="How does useAiChat work?", classification=classification
    )
    assert with_lit[0]["symbol_id"] == "other"
    no_lit = QueryClassification(
        query_class=QueryClass.FEATURE,
        confidence=0.7,
        weights={},
        identifiers=(),
        paths=(),
    )
    without = feature_rerank(
        rows, query="how does the app start", classification=no_lit
    )
    assert without[0]["symbol_id"] == "app"
