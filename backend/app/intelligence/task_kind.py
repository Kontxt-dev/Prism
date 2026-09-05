"""Product task kind for first-party chat / enhance — not QueryClass.

QueryClass.FEATURE is a retrieval channel profile and includes "how"/"where".
Task kind decides prepack, write contract, and which verifier runs.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from app.context.obligations import _BUILD_VERB_RE, evidence_blob_has_impl

CHITCHAT = "chitchat"
EXPLAIN = "explain"
DEBUG = "debug"
CHANGE_EXISTING = "change_existing"
IMPLEMENT_NEW = "implement_new"
MECHANICAL_EDIT = "mechanical_edit"

TaskKind = str


class TaskKindEnum(StrEnum):
    CHITCHAT = CHITCHAT
    EXPLAIN = EXPLAIN
    DEBUG = DEBUG
    CHANGE_EXISTING = CHANGE_EXISTING
    IMPLEMENT_NEW = IMPLEMENT_NEW
    MECHANICAL_EDIT = MECHANICAL_EDIT


_GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank you|ok|okay|yo|sup|good (morning|afternoon|evening))"
    r"[\s!.,?]*$",
    re.IGNORECASE,
)
_CAPABILITIES_RE = re.compile(
    r"\b(what can you do|who are you|your (tools|capabilities)|help me (get started|use this))\b",
    re.IGNORECASE,
)
_REFORMAT_RE = re.compile(
    r"\b(reformat|translate (this|it|the)|shorten (this|it)|make (this|it) (shorter|longer)|"
    r"rewrite (this|it) (more )?clearly)\b",
    re.IGNORECASE,
)
_MECHANICAL_RE = re.compile(
    r"\b(translate|shorten|reformat|reorder|reword|wording|fix (the )?wording|"
    r"typo|grammar|make it (shorter|tighter|clearer)|rename (the )?section)\b",
    re.IGNORECASE,
)
_GROUNDED_EDIT_RE = re.compile(
    r"\b(add more context|expand (this|that|it)|fill in|ground (this|it)|"
    r"more (detail|evidence|citations)|enhance (this|that) (point|section)|"
    r"cite (the )?code|pull in (the )?(real |actual )?code)\b",
    re.IGNORECASE,
)
_DEBUG_RE = re.compile(
    r"\b(bug|broken|unexpected|why (is|does|isn't|doesn't)|doesn't work|does not work|"
    r"regression|crash|failing|root cause|what's wrong|what is wrong)\b",
    re.IGNORECASE,
)
_EXPLAIN_RE = re.compile(
    r"\b(how (does|do|is|are)|where (is|does|do)|what does|explain|walk me through|"
    r"trace|which file|which function)\b",
    re.IGNORECASE,
)
_STACK_SETUP_RE = re.compile(
    r"\b(package\.json|requirements\.txt|go\.mod|pyproject|what (stack|framework|deps|"
    r"dependencies|libraries)|how (is|was) (this|the) (project|app|repo) (set up|structured)|"
    r"tech stack)\b",
    re.IGNORECASE,
)
_CONFIG_RE = re.compile(
    r"\b(config|configuration|env(?:ironment)?|settings?|docker-compose|tsconfig)\b",
    re.IGNORECASE,
)

# Paths that are not source files we should auto-read.
_NON_CODE_PATHS = frozenset({"jira-ticket", "notion-page"})


def looks_like_stack_setup(query: str) -> bool:
    return bool(_STACK_SETUP_RE.search(query or "") or _CONFIG_RE.search(query or ""))


def classify_task_kind(
    text: str,
    *,
    mode: str = "chat",
    canvas_content: str | None = None,
) -> str:
    """Classify before retrieve. Order of rules is load-bearing."""
    q = (text or "").strip()
    is_enhance = (mode or "chat").strip().lower() == "enhance"
    has_canvas = bool((canvas_content or "").strip())

    if not is_enhance:
        if not q or _GREETING_RE.match(q) or _CAPABILITIES_RE.search(q):
            return CHITCHAT
        if _REFORMAT_RE.search(q) and not _EXPLAIN_RE.search(q) and not _BUILD_VERB_RE.search(q):
            return CHITCHAT

    if is_enhance and has_canvas:
        if _GROUNDED_EDIT_RE.search(q):
            return CHANGE_EXISTING
        if _MECHANICAL_RE.search(q) and not _EXPLAIN_RE.search(q) and not _DEBUG_RE.search(q):
            return MECHANICAL_EDIT

    if _DEBUG_RE.search(q):
        return DEBUG

    if _EXPLAIN_RE.search(q) and not _BUILD_VERB_RE.search(q):
        return EXPLAIN

    if _BUILD_VERB_RE.search(q):
        return IMPLEMENT_NEW

    if is_enhance:
        # Draft without build verbs still constructs (e.g. "settings page for orgs").
        return IMPLEMENT_NEW

    if _EXPLAIN_RE.search(q):
        return EXPLAIN

    return EXPLAIN


def prefer_scaffold_for_kind(kind: str, *, mode: str = "chat") -> bool:
    if kind == IMPLEMENT_NEW:
        return True
    if (mode or "").strip().lower() == "enhance" and kind not in {MECHANICAL_EDIT, CHITCHAT}:
        return kind == IMPLEMENT_NEW
    return False


def refine_task_kind(
    kind: str,
    assembled: Any,
    *,
    mode: str = "chat",
) -> str:
    """Adjust kind after assemble using scaffold mode / impl-grade hits."""
    if kind in {CHITCHAT, MECHANICAL_EDIT}:
        return kind

    mode_flag = ""
    symbols: list[dict[str, Any]] = []
    answerability: dict[str, Any] = {}
    if assembled is not None:
        mode_flag = str(getattr(assembled, "mode", "") or "")
        if isinstance(assembled, dict):
            mode_flag = str(assembled.get("mode") or "")
            symbols = list(assembled.get("symbols") or [])
            answerability = assembled.get("answerability") or {}
        else:
            symbols = list(getattr(assembled, "symbols", None) or [])
            ctx = assembled.to_retrieved_context() if hasattr(assembled, "to_retrieved_context") else {}
            if not symbols:
                symbols = list(ctx.get("symbols") or [])
            answerability = getattr(assembled, "answerability", None) or ctx.get("answerability") or {}
            mode_flag = mode_flag or str(ctx.get("mode") or "")

    if mode_flag == "scaffold":
        return IMPLEMENT_NEW

    has_impl = evidence_blob_has_impl(symbols, pack=getattr(assembled, "pack", None) if assembled is not None else None)
    content_reads = content_span_count(symbols)

    if kind == IMPLEMENT_NEW and (has_impl or content_reads >= 2):
        # Build-verb query that actually found an implementation → change existing.
        if (mode or "").strip().lower() != "enhance" or has_impl:
            if has_impl and content_reads:
                return CHANGE_EXISTING

    if (mode or "").strip().lower() == "enhance" and kind not in {DEBUG, MECHANICAL_EDIT}:
        if not has_impl and content_reads < 2:
            ans = answerability if isinstance(answerability, dict) else {}
            if ans.get("answerable") is False or not has_impl:
                return IMPLEMENT_NEW

    return kind


def content_span_count(symbols: list[dict[str, Any]] | None) -> int:
    n = 0
    for row in symbols or []:
        channels = row.get("match_channels") or []
        if "read_file" in channels or row.get("kind") == "file_read":
            if (row.get("code") or row.get("chunk_text") or "").strip():
                n += 1
    return n


def should_skip_prepack(kind: str) -> bool:
    return kind in {CHITCHAT, MECHANICAL_EDIT}


def should_skip_drill(
    kind: str,
    *,
    content_spans: int,
    missing_obligations: bool = False,
) -> bool:
    # Answerability is computed on every turn; skipping the drill without
    # consulting it meant an EXPLAIN question whose own entities were flagged
    # uncovered still never got the chance to search.
    if kind == EXPLAIN and content_spans >= 2 and not missing_obligations:
        return True
    if kind == CHANGE_EXISTING and content_spans >= 2 and not missing_obligations:
        return True
    return False


def should_skip_verification(kind: str) -> bool:
    return kind in {CHITCHAT, MECHANICAL_EDIT}


def is_non_code_path(path: str | None) -> bool:
    p = (path or "").replace("\\", "/").strip().lower()
    if not p:
        return True
    if p in _NON_CODE_PATHS:
        return True
    if p.startswith("jira-") or p.startswith("notion:"):
        return True
    return False
