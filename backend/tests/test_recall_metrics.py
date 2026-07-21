"""Unit tests for recall metric helpers."""

from app.intelligence.recall_metrics import mean_reciprocal_rank, precision_at_k, recall_at_k


def test_precision_at_k_partial_match():
    assert precision_at_k(["Foo.bar", "baz"], ["bar", "Foo"], k=2) == 0.5


def test_recall_at_k_finds_subset():
    assert recall_at_k(["login", "other"], ["login", "logout"], k=2) == 0.5


def test_mrr_no_match():
    assert mean_reciprocal_rank(["a", "b"], ["z"]) == 0.0


def test_mrr_second_position():
    assert mean_reciprocal_rank(["a", "target", "c"], ["target"]) == 0.5
