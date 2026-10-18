"""Pure scoring helpers for log digest ↔ ticket matching (no DB deps)."""

from __future__ import annotations

import re


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def score_digest_ticket_match(
    *,
    top_file: str,
    exception_type: str,
    service: str,
    digest_title: str,
    ticket_title: str,
    ticket_body: str,
) -> float:
    """Heuristic overlap score in [0, 1] between a log digest and a ticket."""
    blob = _norm(f"{ticket_title}\n{ticket_body}")
    if not blob:
        return 0.0
    score = 0.0
    file_key = _norm(top_file).rsplit("/", 1)[-1]
    if top_file and (_norm(top_file) in blob or (file_key and file_key in blob)):
        score += 0.4
    if exception_type and _norm(exception_type) in blob:
        score += 0.35
    if service and service != "unknown" and _norm(service) in blob:
        score += 0.2
    title_bits = [
        t
        for t in re.findall(r"[a-z0-9_]{4,}", _norm(digest_title))
        if t not in {"error", "exception", "failed", "failure", "timeout"}
    ]
    hits = sum(1 for t in title_bits[:6] if t in blob)
    if hits:
        score += min(0.25, 0.08 * hits)
    return min(1.0, score)
