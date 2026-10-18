"""Digest ↔ ticket scoring for durable work relations."""

from __future__ import annotations

from app.work.linker.log_ticket_score import score_digest_ticket_match


def test_score_matches_file_and_exception() -> None:
    score = score_digest_ticket_match(
        top_file="app/payments/charge.py",
        exception_type="TimeoutError",
        service="checkout",
        digest_title="TimeoutError in checkout",
        ticket_title="Checkout timeouts on charge.py",
        ticket_body="Customers see TimeoutError when paying.",
    )
    assert score >= 0.7


def test_score_low_without_overlap() -> None:
    score = score_digest_ticket_match(
        top_file="app/payments/charge.py",
        exception_type="TimeoutError",
        service="checkout",
        digest_title="TimeoutError in checkout",
        ticket_title="Update README badges",
        ticket_body="Docs only.",
    )
    assert score < 0.7
