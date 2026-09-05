"""Unit tests for obligation planning, sanitization, and grounding."""

from __future__ import annotations

from app.context.assembler import ContextAssembler, _fact_is_usable, _split_zones
from app.context.confidence import score_pack_confidence
from app.context.obligations import (
    evidence_blob_has_impl,
    ground_obligations,
    is_searchable_term,
    looks_like_new_feature,
    plan_obligations_heuristic,
    sanitize_search_terms,
)
from app.intelligence.iterative_retrieval import (
    build_expansion_queries,
    merge_iterative_hits,
)
from app.intelligence.query_literals import extract_query_literals


def test_sanitize_drops_english_prose():
    cleaned = sanitize_search_terms(
        [
            "DB write operation",
            "revocation payload signing details",
            "SDK cache update mechanism",
            "revoke_token",
            "sign_revocation",
            "email:send",
        ]
    )
    assert "revoke_token" in cleaned
    assert "sign_revocation" in cleaned
    assert "email:send" in cleaned
    assert "DB write operation" not in cleaned
    assert all(" " not in t for t in cleaned)


def test_is_searchable_rejects_stopwords():
    assert not is_searchable_term("operation")
    assert not is_searchable_term("mechanism")
    assert is_searchable_term("revoke_token")
    assert is_searchable_term("ACTION_SCOPE_MAP")
    assert is_searchable_term("ref-sdk-node")
    assert is_searchable_term("/tokens/revoke")


def test_literals_extract_packages_routes_dsl_calls():
    q = (
        "Trace POST /tokens/{id}/revoke to SDK check() rejecting next call. "
        "Compare enforcement vs ref-sdk-node. How is metadata.amount:gt:1000 parsed?"
    )
    lit = extract_query_literals(q)
    pins = lit.pin_terms(limit=20)
    assert any("ref-sdk" in p for p in pins)
    assert any("revoke" in p for p in pins)
    assert "check" in pins or any("check" in p for p in lit.calls)
    assert any("amount:gt" in p or "metadata.amount" in p for p in pins)


def test_confidence_caps_on_uncovered_obligations():
    hits = [
        {
            "file_path": "backend/token_service.py",
            "qualified_name": "revoke_token",
            "score": 0.9,
            "match_channels": ["exact"],
            "chunk_text": "def revoke_token(): pass",
            "kind": "function",
        }
    ]
    pack = {
        "primary_evidence": hits,
        "coverage": {
            "grounded_entities": ["revoke_token"],
            "uncovered_entities": ["sign_revocation"],
        },
    }
    conf, warnings = score_pack_confidence(
        hits,
        pack=pack,
        query="revocation flow",
        answerability={
            "answerable": False,
            "missing_entities": ["sign_revocation"],
            "uncovered_obligations": [{"id": "revoke_sign", "description": "signing"}],
            "grounded_obligations": [{"id": "revoke_db"}],
            "hop_total": 2,
            "hop_grounded": 1,
            "hop_ratio": 0.5,
            "reason": "uncovered_obligations",
        },
    )
    assert conf <= 0.42
    assert any("obligation" in w.lower() for w in warnings)


def test_confidence_high_only_when_hops_complete():
    hits = [
        {
            "file_path": "backend/token_service.py",
            "qualified_name": "revoke_token",
            "score": 0.9,
            "match_channels": ["exact", "obligation"],
            "chunk_text": "def revoke_token(): pass",
            "kind": "function",
        }
    ]
    pack = {"primary_evidence": hits, "definitions": []}
    conf_partial, _ = score_pack_confidence(
        hits,
        pack=pack,
        query="revocation",
        answerability={
            "answerable": False,
            "grounded_obligations": [{"id": "a"}],
            "uncovered_obligations": [{"id": "b"}],
            "hop_total": 2,
            "hop_grounded": 1,
            "hop_ratio": 0.5,
        },
    )
    conf_full, _ = score_pack_confidence(
        hits,
        pack=pack,
        query="revocation",
        answerability={
            "answerable": True,
            "grounded_obligations": [{"id": "a"}, {"id": "b"}],
            "uncovered_obligations": [],
            "hop_total": 2,
            "hop_grounded": 2,
            "hop_ratio": 1.0,
        },
    )
    assert conf_partial <= 0.42
    assert conf_full >= 0.7


def test_merge_preserves_secondary_scores():
    primary = [{"symbol_id": "a", "score": 1.0, "match_channels": ["exact"]}]
    secondary = [
        {
            "symbol_id": "b",
            "score": 0.55,
            "match_channels": ["obligation"],
            "chunk_text": "revokedTokens",
            "file_path": "enforcement.js",
        }
    ]
    merged = merge_iterative_hits(primary, secondary, limit=5, secondary_boost=1.05)
    by_id = {m["symbol_id"]: m for m in merged}
    assert "b" in by_id
    # Must keep real score magnitude (not ~0.017 sink).
    assert float(by_id["b"]["score"]) >= 0.4


def test_split_zones_reserves_obligation_slots():
    hits = [
        {
            "symbol_id": f"noise{i}",
            "file_path": "landing/next.config.ts",
            "score": 0.99 - i * 0.01,
            "match_channels": ["dense"],
            "name": "nextConfig",
        }
        for i in range(8)
    ] + [
        {
            "symbol_id": "obl1",
            "file_path": "packages/enforcement/src/enforcement.js",
            "score": 0.2,
            "match_channels": ["obligation"],
            "name": "check",
            "chunk_text": "revokedTokens",
        },
        {
            "symbol_id": "obl2",
            "file_path": "backend/token_service.py",
            "score": 0.18,
            "match_channels": ["obligation"],
            "name": "revoke_token",
        },
    ]
    primary, _ = _split_zones(hits, limit=8, reserve_obligation=4)
    ids = {h["symbol_id"] for h in primary}
    assert "obl1" in ids
    assert "obl2" in ids


def test_fact_hygiene_rejects_essay_dumps():
    assert not _fact_is_usable(
        "Based only on the provided Prism evidence, the end-to-end path is only partially observable."
    )
    assert not _fact_is_usable(
        "Evidence is insufficient to answer. " * 5
    )
    assert _fact_is_usable(
        "revoke_token sets TokenStatus.revoked then calls sign_revocation.",
        file_path="backend/token_service.py",
    )


def test_looks_like_new_feature_true_when_nothing_grounds():
    answer = {
        "source": "obligation_grounding",
        "grounded_obligations": [],
        "uncovered_obligations": [{"id": "primary"}],
    }
    assert looks_like_new_feature(
        "implement a webhook retry queue for outbound events", "feature", answer
    )


def test_looks_like_new_feature_false_for_bugfix_verbs():
    answer = {
        "source": "obligation_grounding",
        "grounded_obligations": [],
        "uncovered_obligations": [{"id": "primary"}],
    }
    assert not looks_like_new_feature(
        "why does the export endpoint 500 on large payloads", "feature", answer
    )


def test_looks_like_new_feature_false_when_mostly_grounded():
    answer = {
        "source": "obligation_grounding",
        "grounded_obligations": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
        "uncovered_obligations": [{"id": "d"}],
    }
    assert not looks_like_new_feature(
        "add retry handling to the existing revoke flow", "feature", answer
    )


def test_looks_like_new_feature_true_for_heuristic_source_with_no_pins():
    answer = {
        "source": "heuristic",
        "grounded_obligations": [],
        "uncovered_obligations": [],
    }
    assert looks_like_new_feature("implement dark mode toggle", "feature", answer)


def test_looks_like_new_feature_false_for_heuristic_source_with_a_pin():
    answer = {
        "source": "heuristic",
        "grounded_obligations": [],
        "uncovered_obligations": [],
    }
    assert not looks_like_new_feature(
        "implement retry logic around send_email", "feature", answer
    )


def test_evidence_blob_has_impl_generalizes_beyond_prism_conventions():
    qbot_hits = [
        {
            "file_path": "server/app/routes/questions.py",
            "kind": "function",
            "chunk_text": "def get_user_id_from_token(): ...",
        },
        {"file_path": "server/app/hashing/jwt.py", "kind": "constant"},
    ]
    assert evidence_blob_has_impl(qbot_hits)

    doc_only_hits = [
        {"file_path": "docs/README.md", "kind": "doc"},
        {"file_path": "docs/testing_guide.md", "kind": "doc"},
    ]
    assert not evidence_blob_has_impl(doc_only_hits)


def test_scaffold_docs_search_drops_non_doc_matches():
    assert not ContextAssembler._looks_like_doc("client/src/components/ui/dropdown-menu.jsx")
    assert ContextAssembler._looks_like_doc("docs/README.md")
    assert ContextAssembler._looks_like_doc("CLAUDE.md")
    assert ContextAssembler._looks_like_doc("CONTRIBUTING.md")


def test_scaffold_shared_search_only_labels_real_utilities():
    assert ContextAssembler._looks_like_shared("client/src/lib/utils.js")
    assert ContextAssembler._looks_like_shared("client/src/hooks/use-toast.js")
    assert ContextAssembler._looks_like_shared("server/app/schemas/types.py")
    assert not ContextAssembler._looks_like_shared("client/src/components/ui/textarea.jsx")
    assert not ContextAssembler._looks_like_shared("client/src/components/ui/sheet.jsx")


def test_confidence_scaffold_mode_skips_obligation_hard_cap():
    hits = [
        {
            "file_path": "backend/app/api/routes/webhooks.py",
            "qualified_name": "register_webhook",
            "score": 0.4,
            "match_channels": ["dense", "graph"],
            "chunk_text": "def register_webhook(url): ...",
            "kind": "function",
        },
        {
            "file_path": "CLAUDE.md",
            "qualified_name": None,
            "score": 0.2,
            "match_channels": ["scaffold_docs"],
            "chunk_text": "## Conventions\nRoutes live in app/api/routes.",
            "kind": "doc",
        },
    ]
    pack = {"primary_evidence": hits, "definitions": []}
    answer = {
        "source": "obligation_grounding",
        "answerable": False,
        "uncovered_obligations": [{"id": "primary", "description": "new feature"}],
        "grounded_obligations": [],
        "hop_total": 1,
        "hop_grounded": 0,
    }
    conf_grounded, _ = score_pack_confidence(
        hits, pack=pack, query="implement webhook retries", answerability=answer
    )
    conf_scaffold, warnings = score_pack_confidence(
        hits,
        pack=pack,
        query="implement webhook retries",
        answerability=answer,
        scaffold_mode=True,
    )
    assert conf_grounded <= 0.42
    assert conf_scaffold > conf_grounded
    assert not any("uncovered obligation" in w.lower() for w in warnings)


def test_expansion_queries_are_sanitized():
    expansions = build_expansion_queries(
        [],
        original_query="revocation flow",
        missing_entities=["DB write operation", "revoke_token"],
        followup_searches=["SDK cache update mechanism", "sign_revocation"],
    )
    assert "revoke_token" in expansions
    assert "sign_revocation" in expansions
    assert all(" " not in e for e in expansions)


def test_assemble_accepts_prefer_scaffold_default_false():
    import inspect

    from app.context.assembler import ContextAssembler

    sig = inspect.signature(ContextAssembler.assemble)
    assert "prefer_scaffold" in sig.parameters
    assert sig.parameters["prefer_scaffold"].default is False
    assert "pinned_work_key" in sig.parameters
    assert sig.parameters["auto_read"].default is False
