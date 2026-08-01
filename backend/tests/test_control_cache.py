"""Control-plane cache tests."""

from __future__ import annotations

from app.control.cache import (
    cache_key,
    clear_cache,
    get_cached,
    queries_similar,
    set_cached,
)


def test_cache_roundtrip() -> None:
    clear_cache()
    key = cache_key(
        project_id="p1",
        query="Where is assemble?",
        retrieval_mode="exact",
        contract_profile="digest",
    )
    set_cached(key, {"contract": {"formatted_prompt": "x"}, "assembled_stub": {"pack": {}}})
    hit = get_cached(key)
    assert hit is not None
    assert hit["contract"]["formatted_prompt"] == "x"
    clear_cache()
    assert get_cached(key) is None


def test_queries_similar() -> None:
    assert queries_similar("fix preToolUse empty stdout", "fix empty stdout preToolUse")
    assert not queries_similar("where is assembler", "add payment webhook")
