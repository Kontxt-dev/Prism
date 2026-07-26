"""Unit tests for query literals, confidence, and answerability heuristics."""

from __future__ import annotations

from app.context.confidence import score_pack_confidence
from app.intelligence.iterative_retrieval import heuristic_answerability
from app.intelligence.query_literals import extract_query_literals, zoekt_literal_query


def test_extract_literals_for_scope_mapping_query():
    q = "How does the SDK map an action name like send_email to a required scope like email:send?"
    lit = extract_query_literals(q)
    pins = lit.pin_terms()
    assert "send_email" in pins
    assert "email:send" in pins
    assert zoekt_literal_query("email:send").startswith("regex:")


def test_extract_hyphen_package_and_condition_dsl():
    q = "Compare ref-sdk-node vs enforcement; parse metadata.amount:gt:1000"
    lit = extract_query_literals(q)
    pins = lit.pin_terms(limit=16)
    assert "ref-sdk-node" in pins
    assert any("amount:gt" in p or p == "metadata.amount:gt:1000" for p in pins)

def test_confidence_caps_when_entities_uncovered():
    hits = [
        {
            "file_path": "examples/email_agent/agent.py",
            "qualified_name": "send_email",
            "score": 0.9,
            "match_channels": ["exact", "lexical"],
            "chunk_text": "def send_email(): pass",
            "kind": "function",
        }
    ]
    pack = {
        "primary_evidence": [{"chunk_text": "def send_email(): pass", "file_path": hits[0]["file_path"]}],
        "coverage": {
            "grounded_entities": ["send_email"],
            "uncovered_entities": ["email:send", "ACTION_SCOPE_MAP"],
        },
    }
    conf, warnings = score_pack_confidence(
        hits,
        pack=pack,
        query="map send_email to email:send",
        answerability={"answerable": False, "missing_entities": ["email:send"], "reason": "missing"},
    )
    assert conf < 0.45
    assert any("Missing" in w or "Uncovered" in w or "Answerability" in w for w in warnings)


def test_heuristic_answerability_requires_mapping_entity():
    hits = [
        {
            "file_path": "examples/email_agent/agent.py",
            "name": "send_email",
            "chunk_text": "enforce(action='gmail.send')",
            "kind": "function",
            "score": 0.9,
        }
    ]
    result = heuristic_answerability(
        "How does send_email map to email:send?",
        hits,
    )
    assert "email:send" in result.missing_entities or not result.answerable
