"""Parse user query constraints: exclusions, preferences, and soft negations."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


NEGATION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bdo\s+not\s+(?:use|include|reference|cite|mention)\s+([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\bdon't\s+(?:use|include|reference|cite|mention)\s+([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\bavoid\s+([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\b(?:exclude|skip|ignore)\s+([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\bwithout\s+(?:using\s+)?([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\bno\s+([A-Za-z0-9_./\-]+)\s+(?:files?|modules?|demos?|examples?)\b", re.I),
]

PREFERENCE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"\bprefer\s+([A-Za-z0-9_./\-]+)(?:\s+(?:over|to|not|instead\s+of)\s+([A-Za-z0-9_./\-]+))?",
        re.I,
    ),
    re.compile(r"\bfocus\s+on\s+([A-Za-z0-9_./\-]+)", re.I),
    re.compile(r"\buse\s+([A-Za-z0-9_./\-]+)\s+instead(?:\s+of\s+([A-Za-z0-9_./\-]+))?", re.I),
    re.compile(r"\b(?:stick\s+to|rely\s+on)\s+([A-Za-z0-9_./\-]+)", re.I),
]

# Noise tokens that should never become exclusions/preferences alone.
_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "it",
        "code",
        "file",
        "files",
        "module",
        "modules",
        "any",
        "all",
        "other",
        "something",
    }
)


@dataclass(frozen=True)
class QueryConstraints:
    """Structured constraints extracted from a natural-language query."""

    exclusions: tuple[str, ...] = ()
    preferences: tuple[str, ...] = ()
    preference_over: tuple[tuple[str, str], ...] = ()  # (prefer, over)
    raw_negations: tuple[dict[str, str], ...] = field(default_factory=tuple)

    def pin_terms(self) -> list[str]:
        return list(self.preferences)

    def exclusion_terms(self) -> list[str]:
        return list(self.exclusions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exclusions": list(self.exclusions),
            "preferences": list(self.preferences),
            "preference_over": [list(p) for p in self.preference_over],
            "raw_negations": list(self.raw_negations),
        }


def _normalize_term(raw: str) -> str | None:
    term = (raw or "").strip().strip("\"'`.,;:()[]{}")
    if not term or term.lower() in _STOP:
        return None
    # Drop trailing punctuation / path junk
    term = term.rstrip("/\\")
    if len(term) < 2:
        return None
    return term


def parse_query_constraints(query: str) -> QueryConstraints:
    """Extract exclusions and preferences from a user query."""
    text = query or ""
    exclusions: list[str] = []
    preferences: list[str] = []
    preference_over: list[tuple[str, str]] = []
    raw_negations: list[dict[str, str]] = []

    # Multi-term: "do not use demos or stripe_block_demo"
    for match in re.finditer(
        r"\b(?:do\s+not|don't)\s+(?:use|include|reference|cite|mention)\s+"
        r"([A-Za-z0-9_./\-]+(?:\s+or\s+[A-Za-z0-9_./\-]+)*)",
        text,
        flags=re.I,
    ):
        for raw_term in re.split(r"\s+or\s+", match.group(1), flags=re.I):
            term = _normalize_term(raw_term)
            if term is None:
                continue
            exclusions.append(term)
            raw_negations.append({"term": term, "context": match.group(0)})

    for pattern in NEGATION_PATTERNS:
        for match in pattern.finditer(text):
            term = _normalize_term(match.group(1))
            if term is None:
                continue
            exclusions.append(term)
            raw_negations.append({"term": term, "context": match.group(0)})

    if re.search(r"\bprefer\s+real\s+api\s+routes?\b", text, re.I):
        preferences.append("api")
        preferences.append("routes")

    for pattern in PREFERENCE_PATTERNS:
        for match in pattern.finditer(text):
            preferred = _normalize_term(match.group(1))
            if preferred is None:
                continue
            preferences.append(preferred)
            over = None
            if match.lastindex and match.lastindex >= 2 and match.group(2):
                over = _normalize_term(match.group(2))
                if over:
                    preference_over.append((preferred, over))
                    exclusions.append(over)

    # Deduplicate preserving order (case-insensitive)
    def _dedupe(items: list[str]) -> tuple[str, ...]:
        seen: set[str] = set()
        out: list[str] = []
        for item in items:
            key = item.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
        return tuple(out)

    return QueryConstraints(
        exclusions=_dedupe(exclusions),
        preferences=_dedupe(preferences),
        preference_over=tuple(dict.fromkeys(preference_over)),
        raw_negations=tuple(raw_negations),
    )


def apply_constraints(
    rows: list[dict[str, Any]],
    constraints: QueryConstraints,
    *,
    exclusion_penalty: float = 0.9,
    preference_boost: float = 0.35,
) -> list[dict[str, Any]]:
    """Apply hard exclusion penalties and preference boosts to ranked hits.

    Exclusion multiplies score by (1 - exclusion_penalty) when path/name matches.
    Preference adds preference_boost (and 2x path affinity when path contains term).
    """
    if not rows or (not constraints.exclusions and not constraints.preferences):
        return rows

    excl = [e.lower() for e in constraints.exclusions]
    prefs = [p.lower() for p in constraints.preferences]
    out: list[dict[str, Any]] = []
    for row in rows:
        hit = dict(row)
        path = (hit.get("file_path") or "").replace("\\", "/").lower()
        name = (hit.get("name") or hit.get("qualified_name") or "").lower()
        blob = f"{path} {name}"
        score = float(hit.get("score") or 0.0)
        features = dict(hit.get("constraint_features") or {})

        excluded = False
        for term in excl:
            if term and (term in path or term in name or term in blob):
                score *= max(0.0, 1.0 - exclusion_penalty)
                features["excluded"] = term
                excluded = True
                channels = set(hit.get("match_channels") or [])
                channels.add("exclusion_penalty")
                hit["match_channels"] = sorted(channels)
                break

        if not excluded:
            for term in prefs:
                if term and (term in path or term in name):
                    boost = preference_boost
                    if term in path:
                        boost *= 2.0
                    score += boost
                    features["preferred"] = term
                    channels = set(hit.get("match_channels") or [])
                    channels.add("preference_boost")
                    hit["match_channels"] = sorted(channels)
                    break

        hit["score"] = score
        if features:
            hit["constraint_features"] = features
        out.append(hit)

    out.sort(key=lambda r: float(r.get("score") or 0.0), reverse=True)
    return out
