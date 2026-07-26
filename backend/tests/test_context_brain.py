"""Unit tests for concept expansion and confidence (no index required)."""

from __future__ import annotations

from app.context.concept_expand import expand_query_concepts, expansion_terms
from app.context.confidence import score_pack_confidence
from app.intelligence.query_classify import QueryClass, classify_query


def test_expand_gating_adds_enforcement_terms():
    q = "What is the layer thats being used gating?"
    expanded = expand_query_concepts(q)
    assert "enforcement" in expanded.lower() or "policy" in expanded.lower()
    terms = expansion_terms(q)
    assert any(t in {"enforcement", "policy", "enforce", "authorize"} for t in terms)


def test_architecture_weights_keep_exact_usable():
    c = classify_query("What is the layer thats being used gating?")
    assert c.query_class == QueryClass.ARCHITECTURE
    assert c.weights["exact"] >= 0.8
    assert c.weights["sparse"] >= 1.2


def test_confidence_low_without_code():
    hits = [{"score": 0.05, "file_path": "landing/HowItWorks.tsx", "match_channels": ["dense"]}]
    pack = {"primary_evidence": [{"file_path": "landing/HowItWorks.tsx"}]}
    conf, warnings = score_pack_confidence(hits, pack=pack)
    assert conf < 0.5
    assert any("low" in w.lower() or "Little" in w or "docs" in w.lower() for w in warnings)


def test_confidence_higher_with_code_and_channels():
    hits = [
        {
            "score": 0.2,
            "file_path": "packages/sdk/enforcement.py",
            "match_channels": ["sparse", "dense"],
        },
        {
            "score": 0.15,
            "file_path": "packages/sdk/policy.py",
            "match_channels": ["lexical", "graph"],
        },
    ]
    pack = {
        "primary_evidence": [
            {"file_path": "packages/sdk/enforcement.py", "chunk_text": "def check():\n  pass"},
            {"file_path": "packages/sdk/policy.py", "chunk_text": "def check_policy():\n  pass"},
        ]
    }
    conf, _ = score_pack_confidence(hits, pack=pack)
    assert conf >= 0.55
