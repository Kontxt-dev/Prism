"""Retrieval ranking regressions."""

from __future__ import annotations

from app.intelligence.query_classify import QueryClass, QueryClassification
from app.intelligence.retrieval import feature_rerank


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
    without = feature_rerank(rows, query="how does the app start", classification=no_lit)
    assert without[0]["symbol_id"] == "app"
