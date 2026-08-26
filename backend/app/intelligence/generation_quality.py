"""Shared helpers for detecting incomplete / truncated model generations."""

from __future__ import annotations

import re

_DANGLING_CONNECTORS = frozenset(
    {
        "the",
        "a",
        "an",
        "to",
        "of",
        "and",
        "or",
        "with",
        "holds",
        "via",
        "into",
        "from",
        "for",
        "as",
        "is",
        "are",
        "was",
        "were",
    }
)

_NUMBERED_ITEM_RE = re.compile(r"(?m)^\s*\d+\.\s+")


def looks_truncated(text: str | None) -> bool:
    """Return True when model output likely stopped mid-sentence / mid-token."""
    raw = (text or "").rstrip()
    if not raw:
        return False

    # Unbalanced inline code fence or backtick.
    if raw.count("```") % 2 == 1:
        return True
    # Odd number of single backticks often means cut mid-`code`.
    if raw.count("`") % 2 == 1:
        return True

    # Ends inside an unclosed paren/bracket after a backtick type annotation, etc.
    if raw.endswith("(") or raw.endswith("[") or raw.endswith("{") or raw.endswith(","):
        return True

    # Trailing incomplete markdown bold/italic marker.
    if raw.endswith("**") or raw.endswith("*"):
        return True

    # Numbered list that ends without a terminal punctuation and mid-phrase.
    if _NUMBERED_ITEM_RE.search(raw):
        last_line = raw.splitlines()[-1].strip()
        if last_line and not last_line[-1] in ".!?:;)]}\"'`":
            # Allow short complete titles; flag dangling connectors / open types.
            tokens = re.findall(r"[A-Za-z0-9_*]+", last_line)
            if tokens and tokens[-1].lower().rstrip(".*") in _DANGLING_CONNECTORS:
                return True
            if last_line.endswith(("`", "(", "*", '"', "'")):
                return True
            # Mid-sentence cut: last line has a backtick type then open paren.
            if "`" in last_line and ("(" in last_line) and not last_line.rstrip().endswith(")"):
                return True

    # Generic: ends with dangling connector word.
    last_word_match = re.search(r"([A-Za-z]{1,20})\s*$", raw)
    if last_word_match and last_word_match.group(1).lower() in _DANGLING_CONNECTORS:
        return True

    return False
