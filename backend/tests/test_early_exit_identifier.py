"""Early-exit gates for identifier / literal-pin heavy queries."""

from app.config import settings
from app.intelligence.query_classify import QueryClass, classify_query


def test_early_exit_settings_defaults():
    assert settings.retrieval_early_exit_enabled is True
    assert settings.retrieval_skip_dense_on_literal_pins is True


def test_identifier_query_class_for_early_exit():
    c = classify_query("Where is revoke_token defined?")
    assert c.query_class in {QueryClass.IDENTIFIER, QueryClass.FEATURE, QueryClass.GENERAL}
    # Pure symbol lookups should be identifier-ish or at least not architecture.
    assert c.query_class != QueryClass.ARCHITECTURE


def test_early_exit_condition_logic():
    """Mirror search early-exit predicate without spinning up QueryService."""
    query_class = "identifier"
    pin_terms = ["revoke_token"]
    literal_pin_rows = [
        {
            "qualified_name": "backend.tokens.revoke_token",
            "file_path": "backend/tokens.py",
            "chunk_text": "def revoke_token(): pass",
        }
    ]
    pin_blob = " ".join(
        " ".join(str(r.get(k) or "") for k in ("qualified_name", "file_path", "chunk_text"))
        for r in literal_pin_rows
    ).lower()
    covered = sum(1 for t in pin_terms if t.lower() in pin_blob)
    skip_dense = (
        settings.retrieval_early_exit_enabled
        and settings.retrieval_skip_dense_on_literal_pins
        and query_class in {"identifier", "stack_trace"}
        and bool(literal_pin_rows)
        and covered >= max(1, min(2, len(pin_terms)))
    )
    assert skip_dense is True
