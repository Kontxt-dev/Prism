"""Fingerprint, cite-or-drop, fail-promotion. Code, not an LLM."""

from __future__ import annotations

import hashlib
from typing import Any

from app.intelligence.secret_gate import content_looks_like_secret, redact_env_example
from app.project_eval.paths import posix_path
from app.project_eval.schemas import EvidenceSpan, FindingDraft
from app.project_eval.sources import window_lines

NIT_AREAS = frozenset()  # style/docs never arrive as findings if stages filter them
ELISION = "..."


def fingerprint(
    *,
    area: str,
    path: str,
    symbol_qname: str | None,
    candidate_kind: str | None,
    start_byte: int | None,
    start_line: int | None,
) -> str:
    loc = start_byte if start_byte is not None else start_line
    raw = "|".join(
        [
            str(area or ""),
            posix_path(path or ""),
            str(symbol_qname or ""),
            str(candidate_kind or ""),
            str(loc if loc is not None else ""),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def snippet_is_elided(snippet: str) -> bool:
    return ELISION in (snippet or "")


def snippet_matches_window(source: str, start_line: int, end_line: int, snippet: str) -> bool:
    if snippet_is_elided(snippet):
        return False
    window = window_lines(source, start_line, end_line)
    needle = (snippet or "").strip()
    if not needle:
        return bool(window.strip())
    return needle in window


def strip_secrets(text: str) -> str:
    raw = text or ""
    if "-----BEGIN" in raw and "PRIVATE KEY" in raw:
        return "<REDACTED_PRIVATE_KEY>"
    if content_looks_like_secret(raw):
        return redact_env_example(raw)
    return raw


def indexed_path_in_output(indexed_paths: list[str], stdout: str) -> list[tuple[str, int | None]]:
    """Membership: if an indexed path string appears in stdout, treat as a hit.

    Line number = digits immediately after the path when present. No traceback regex.
    """
    hits: list[tuple[str, int | None]] = []
    text = stdout or ""
    for path in indexed_paths:
        p = posix_path(path)
        if not p or p not in text:
            continue
        line: int | None = None
        idx = text.find(p)
        rest = text[idx + len(p) : idx + len(p) + 16]
        if rest.startswith(":") or rest.startswith("("):
            digits = []
            for ch in rest[1:]:
                if ch.isdigit():
                    digits.append(ch)
                else:
                    break
            if digits:
                line = int("".join(digits))
        hits.append((p, line))
    return hits


def apply_fail_promotion(
    *,
    specialist_verdict: str,
    validator_verdict: str | None,
    specialist_window_ok: bool,
    validator_window_ok: bool,
    oracle_fail: bool,
    connection_refused: bool = False,
    mutation_survivor: bool = False,
    emd: str | None = None,
    is_nit: bool = False,
) -> tuple[str, str | None]:
    """Return (verdict, signal). Never fail on LLM alone or connection refused."""
    if is_nit:
        return "unknown", None
    if connection_refused:
        return "unknown", None
    if oracle_fail:
        return "fail", "oracle"
    if mutation_survivor:
        if emd == "not_equivalent":
            return "fail", "mutation"
        return "unknown", None
    if (
        specialist_verdict == "fail"
        and validator_verdict == "fail"
        and specialist_window_ok
        and validator_window_ok
    ):
        return "fail", "dual_agree"
    if specialist_verdict == "fail" and validator_verdict is None:
        return "unknown", None
    return "unknown", None


def stamp_fingerprint(
    draft: FindingDraft,
    *,
    symbol_qname: str | None = None,
    start_byte: int | None = None,
) -> FindingDraft | None:
    """Assign a fingerprint from the first path:line span. Oracles need this before merge."""
    if draft.fingerprint:
        return draft
    if not draft.evidence:
        return None
    span = draft.evidence[0]
    path = posix_path(span.path)
    if not path or span.start_line < 1:
        return None
    draft.fingerprint = fingerprint(
        area=draft.area,
        path=path,
        symbol_qname=symbol_qname,
        candidate_kind=draft.candidate_kind,
        start_byte=start_byte if start_byte is not None else span.start_byte,
        start_line=span.start_line,
    )
    return draft


def reread_evidence(
    *,
    source_by_path: dict[str, str],
    evidence: list[EvidenceSpan] | list[dict[str, Any]],
    keep_span_if_empty: bool = False,
) -> tuple[list[EvidenceSpan], bool]:
    """Replace LLM snippets with the actual file window. Elided snippets cannot fail."""
    out: list[EvidenceSpan] = []
    all_ok = True
    for item in evidence:
        if isinstance(item, EvidenceSpan):
            span = item
        else:
            span = EvidenceSpan(
                path=str(item.get("path") or ""),
                start_line=int(item.get("start_line") or 0),
                end_line=int(item.get("end_line") or item.get("start_line") or 0),
                snippet=str(item.get("snippet") or ""),
                start_byte=item.get("start_byte"),
                end_byte=item.get("end_byte"),
            )
        if not span.path or span.start_line < 1:
            all_ok = False
            continue
        source = source_by_path.get(posix_path(span.path), "")
        window = window_lines(source, span.start_line, span.end_line)
        if not window.strip():
            all_ok = False
            if keep_span_if_empty:
                out.append(
                    EvidenceSpan(
                        path=posix_path(span.path),
                        start_line=span.start_line,
                        end_line=max(span.start_line, span.end_line),
                        snippet="",
                        start_byte=span.start_byte,
                        end_byte=span.end_byte,
                    )
                )
            continue
        claimed = (span.snippet or "").strip()
        if claimed and snippet_is_elided(claimed):
            all_ok = False
            continue
        if claimed and claimed not in window and claimed not in source:
            all_ok = False
            continue
        out.append(
            EvidenceSpan(
                path=posix_path(span.path),
                start_line=span.start_line,
                end_line=max(span.start_line, span.end_line),
                snippet=strip_secrets(window)[:2000],
                start_byte=span.start_byte,
                end_byte=span.end_byte,
            )
        )
    if not out:
        all_ok = False
    return out, all_ok


def cite_or_drop(
    draft: FindingDraft,
    *,
    source_by_path: dict[str, str],
    specialist_verdict: str,
    validator_verdict: str | None,
    oracle_fail: bool = False,
    connection_refused: bool = False,
    mutation_survivor: bool = False,
    emd: str | None = None,
    is_nit: bool = False,
    start_byte: int | None = None,
    symbol_qname: str | None = None,
) -> FindingDraft | None:
    keep_span = oracle_fail or mutation_survivor
    evidence, window_ok = reread_evidence(
        source_by_path=source_by_path,
        evidence=draft.evidence,
        keep_span_if_empty=keep_span,
    )
    if not evidence:
        return None
    draft.evidence = evidence
    path = evidence[0].path
    kind = draft.candidate_kind
    draft.fingerprint = fingerprint(
        area=draft.area,
        path=path,
        symbol_qname=symbol_qname,
        candidate_kind=kind,
        start_byte=start_byte,
        start_line=evidence[0].start_line,
    )
    verdict, signal = apply_fail_promotion(
        specialist_verdict=specialist_verdict,
        validator_verdict=validator_verdict,
        specialist_window_ok=window_ok,
        validator_window_ok=window_ok if validator_verdict is not None else False,
        oracle_fail=oracle_fail,
        connection_refused=connection_refused,
        mutation_survivor=mutation_survivor,
        emd=emd,
        is_nit=is_nit,
    )
    draft.verdict = verdict  # type: ignore[assignment]
    draft.signal = signal  # type: ignore[assignment]
    if verdict != "fail":
        draft.signal = None
    return draft
