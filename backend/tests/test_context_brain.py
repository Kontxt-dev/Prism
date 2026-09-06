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
            "kind": "function",
            "file_class": "production",
        },
        {
            "score": 0.15,
            "file_path": "packages/sdk/policy.py",
            "match_channels": ["lexical", "graph"],
            "kind": "function",
            "file_class": "production",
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


# ── Fix 3: Body-Grounding Gate ────────────────────────────────────────────────


def test_confidence_capped_without_impl_hits():
    """hop_ratio=1.0 + answerable=True but no impl hits: confidence must stay ≤ 0.80."""
    # Hits with no file_class or body-kind to simulate identity-grounded hops
    hits = [
        {
            "score": 0.3,
            "file_path": "src/config/constants.ts",
            "match_channels": ["dense", "sparse"],
            # No kind / file_class → impl_hits = 0
        },
    ]
    answerability = {
        "answerable": True,
        "hop_total": 2,
        "hop_grounded": 2,
        "grounded_obligations": [{"id": "primary"}, {"id": "literals"}],
        "uncovered_obligations": [],
    }
    conf, _ = score_pack_confidence(hits, answerability=answerability)
    # Without impl_hits the +0.08 body-grounding boost must NOT apply
    assert conf <= 0.80, f"confidence must be ≤ 0.80 without impl_hits, got {conf}"


def test_confidence_hard_ceiling():
    """No matter how many factors stack, confidence must never exceed 0.90."""
    hits = [
        {
            "score": 0.99,
            "file_path": "src/core/engine.py",
            "match_channels": ["dense", "sparse", "exact", "graph"],
            "kind": "function",
            "file_class": "production",
            "rerank_score": 0.95,
        }
        for _ in range(12)
    ]
    answerability = {
        "answerable": True,
        "hop_total": 4,
        "hop_grounded": 4,
        "grounded_obligations": [
            {"id": "primary"},
            {"id": "callers"},
            {"id": "literals"},
            {"id": "extra"},
        ],
        "uncovered_obligations": [],
    }
    pack = {
        "primary_evidence": [
            {"file_path": "src/core/engine.py", "chunk_text": "def run(): pass"}
        ]
    }
    conf, _ = score_pack_confidence(hits, pack=pack, answerability=answerability)
    assert conf <= 0.90, f"confidence must never exceed 0.90, got {conf}"


def test_confidence_caps_on_hop_pending_and_owner_only():
    hits = [
        {
            "score": 0.99,
            "file_path": "src/hooks/useX.ts",
            "match_channels": ["dense", "sparse"],
            "kind": "function",
            "file_class": "production",
            "rerank_score": 0.9,
        }
    ]
    answerability = {
        "answerable": True,
        "hop_total": 1,
        "hop_grounded": 1,
        "grounded_obligations": [{"id": "primary"}],
        "uncovered_obligations": [],
    }
    pending, warnings = score_pack_confidence(
        hits, answerability=answerability, hop_pending=["./useXData"]
    )
    assert pending <= 0.55
    owner, _ = score_pack_confidence(
        hits, answerability=answerability, owner_only_read=True
    )
    assert owner <= 0.55
