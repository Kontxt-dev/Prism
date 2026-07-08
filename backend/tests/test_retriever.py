"""Unit tests for hybrid file retriever scoring (F19)."""
from __future__ import annotations

from app.indexer.retriever import ScoredFile, _keyword_score, _rrf, _tokenize


def test_tokenize_strips_stop_words():
    tokens = _tokenize("Fix the authentication bug in login")
    assert "the" not in tokens
    assert "authentication" in tokens
    assert "login" in tokens


def test_keyword_score_prefers_path_and_symbol_matches():
    query = set(_tokenize("auth login handler"))
    score = _keyword_score(
        query_tokens=query,
        path="backend/app/api/routes/auth.py",
        language="python",
        domain="auth",
        summary="JWT login and session handling",
        symbol_names=["login_user", "refresh_token"],
    )
    assert score > 5.0


def test_rrf_merges_two_ranked_lists():
    keyword_ranks = {"a.py": 1, "b.py": 2}
    semantic_ranks = {"b.py": 1, "c.py": 2}
    fused = _rrf(keyword_ranks, semantic_ranks)
    assert fused["b.py"] > fused["a.py"]
    assert fused["b.py"] > fused["c.py"]
    assert "a.py" in fused and "c.py" in fused


def test_scored_file_dataclass():
    sf = ScoredFile(
        path="x.py",
        language="python",
        domain="api",
        summary="demo",
        score=0.5,
        match_reason="keyword",
    )
    assert sf.path == "x.py"
