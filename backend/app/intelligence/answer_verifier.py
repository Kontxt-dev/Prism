"""Claim ledger + mechanical citation / entailment verification."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.intelligence.citation_scan import scan_citations
from app.intelligence.evidence_span import (
    EvidenceSpan,
    build_evidence_pack,
    make_evidence_id,
    source_hash,
)
from app.intelligence.markdown_doc import parse_markdown, split_sentences

# Keep re-exports for existing imports.
__all__ = [
    "EvidenceSpan",
    "Claim",
    "VerificationReport",
    "make_evidence_id",
    "source_hash",
    "build_evidence_pack",
    "extract_claims_from_answer",
    "verify_answer",
    "render_citation",
]


_EXISTING_BEHAVIOR_RE = re.compile(
    r"\b(already|currently|does not|doesn't|will not|the code (does|is)|"
    r"this (function|file|endpoint|handler) (does|is)|implemented|buffers|blocks|"
    r"guarantees|existing behavior)\b",
    re.IGNORECASE,
)


def _iter_json_objects(text: str, key: str) -> list[dict[str, Any]]:
    """Balanced-brace scan for top-level objects containing ``key``.

    ``re.compile(r'\\{\\s*"claim"\\s*:.*?\\}', re.DOTALL)`` stopped at the first
    ``}``, so any claim carrying a nested object or an escaped brace in a string
    failed to parse and was silently dropped — the model's own claim ledger
    thrown away in favour of sentence splitting.
    """
    body = text or ""
    out: list[dict[str, Any]] = []
    idx = 0
    while True:
        idx = body.find("{", idx)
        if idx < 0:
            return out
        depth = 0
        in_string = False
        escaped = False
        end = -1
        for pos in range(idx, len(body)):
            ch = body[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = pos + 1
                    break
        if end < 0:
            return out
        try:
            payload = json.loads(body[idx:end])
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and payload.get(key):
            out.append(payload)
            idx = end
        else:
            idx += 1


@dataclass
class Claim:
    claim_id: str
    text: str
    kind: str  # observed|inferred|assumption|recommendation
    evidence_ids: list[str] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    supported: bool | None = None
    notes: str | None = None
    rendered_citations: list[str] = field(default_factory=list)


@dataclass
class VerificationReport:
    ok: bool
    claims: list[Claim]
    citation_precision: float
    unsupported_claims: list[str]
    unauthorized_citations: list[str]
    hash_mismatches: list[str]
    missing_obligations: list[str]
    abstain: bool
    confidence: float
    status: str = "verified_partial"  # verified_complete|verified_partial|insufficient_evidence|...
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "claims": [asdict(c) for c in self.claims],
            "citation_precision": self.citation_precision,
            "unsupported_claims": self.unsupported_claims,
            "unauthorized_citations": self.unauthorized_citations,
            "hash_mismatches": self.hash_mismatches,
            "missing_obligations": self.missing_obligations,
            "abstain": self.abstain,
            "confidence": self.confidence,
            "status": self.status,
            "warnings": self.warnings,
        }


def render_citation(span: EvidenceSpan) -> str:
    return f"{span.path}:{span.start_line}-{span.end_line}"


def _index_evidence(evidence: list[EvidenceSpan]) -> dict[str, list[EvidenceSpan]]:
    by_path: dict[str, list[EvidenceSpan]] = {}
    for span in evidence:
        key = span.path.replace("\\", "/")
        by_path.setdefault(key, []).append(span)
        # Also index by basename for softer linking.
        base = key.rsplit("/", 1)[-1]
        by_path.setdefault(base, []).append(span)
    return by_path


def _pick_span(
    by_path: dict[str, list[EvidenceSpan]],
    path: str,
    start: int | None = None,
    end: int | None = None,
) -> EvidenceSpan | None:
    key = path.replace("\\", "/")
    candidates = by_path.get(key) or by_path.get(key.rsplit("/", 1)[-1]) or []
    if not candidates:
        # Suffix match
        for stored_path, spans in by_path.items():
            if stored_path.endswith(key) or key.endswith(stored_path):
                candidates = spans
                break
    if not candidates:
        return None
    if start is None:
        return candidates[0]
    end = end or start
    for span in candidates:
        if span.start_line <= start and span.end_line >= end:
            return span
    return None


def _link_sentence_to_evidence(
    sentence: str,
    evidence: list[EvidenceSpan],
    by_path: dict[str, list[EvidenceSpan]],
) -> tuple[list[str], list[str]]:
    evidence_ids: list[str] = []
    citations: list[str] = []

    # Line-anchored citations first; bare path mentions only if none resolved.
    found = scan_citations(sentence, include_fences=True)
    for anchored in (True, False):
        if evidence_ids and anchored is False:
            break
        for citation in found:
            if (citation.start_line is not None) is not anchored:
                continue
            span = _pick_span(by_path, citation.path, citation.start_line, citation.end_line)
            if span:
                evidence_ids.append(span.evidence_id)
                citations.append(render_citation(span))

    if not evidence_ids:
        # Token-overlap fallback against retrieved spans.
        best: EvidenceSpan | None = None
        best_score = 0.0
        for span in evidence:
            if _soft_entailment(sentence, span.text):
                score = _overlap_ratio(sentence, span.text)
                if score > best_score:
                    best_score = score
                    best = span
        if best and best_score >= 0.2:
            evidence_ids.append(best.evidence_id)
            citations.append(render_citation(best))

    # Dedupe preserving order
    seen: set[str] = set()
    uniq_ids: list[str] = []
    for eid in evidence_ids:
        if eid not in seen:
            seen.add(eid)
            uniq_ids.append(eid)
    return uniq_ids, citations


def extract_claims_from_answer(answer: str, evidence: list[EvidenceSpan]) -> list[Claim]:
    """Extract claims from structured JSON fragments or prose with citations."""
    claims: list[Claim] = []
    by_path = _index_evidence(evidence)
    by_id = {e.evidence_id: e for e in evidence}

    # Prefer structured claim objects if the model emitted them.
    for idx, payload in enumerate(_iter_json_objects(answer or "", "claim")):
        eids = [str(x) for x in (payload.get("evidence_ids") or []) if x in by_id]
        quotes = [str(q) for q in (payload.get("quotes") or []) if q]
        kind = str(payload.get("certainty") or payload.get("kind") or "observed")
        if kind not in {"observed", "inferred", "assumption", "recommendation"}:
            kind = "observed" if eids else "inferred"
        citations = [render_citation(by_id[eid]) for eid in eids if eid in by_id]
        claims.append(
            Claim(
                claim_id=f"c{idx + 1}",
                text=str(payload["claim"]).strip(),
                kind=kind,
                evidence_ids=eids,
                quotes=quotes,
                rendered_citations=citations,
            )
        )
    if claims:
        return claims

    # Sentence-split prose only: a fenced code block is quoted evidence, not a
    # claim, and splitting on every "." turned each of its lines into one.
    doc = parse_markdown(answer or "")
    sentences = [s for _line, block in doc.prose_blocks() for s in split_sentences(block)]
    for idx, sentence in enumerate(sentences):
        cleaned = sentence.strip()
        if len(cleaned) < 20:
            continue
        # Skip the calibrated abstention prefix as a claim.
        if cleaned.lower().startswith("calibrated abstention"):
            continue
        evidence_ids, citations = _link_sentence_to_evidence(cleaned, evidence, by_path)
        kind = "observed" if evidence_ids else "inferred"
        if any(w in cleaned.lower() for w in ("should", "recommend", "consider")):
            kind = "recommendation"
        elif any(w in cleaned.lower() for w in ("assume", "probably", "likely")):
            kind = "assumption"
        claims.append(
            Claim(
                claim_id=f"c{idx + 1}",
                text=cleaned,
                kind=kind,
                evidence_ids=evidence_ids,
                rendered_citations=citations,
            )
        )
    return claims


def verify_answer(
    *,
    answer: str,
    evidence_rows: list[dict[str, Any]],
    missing_obligations: list[str] | None = None,
    min_citation_precision: float = 0.98,
    require_quotes: bool = False,
) -> VerificationReport:
    from app.intelligence.generation_quality import looks_truncated

    # Incomplete generation is not insufficient evidence — flag honestly.
    if looks_truncated(answer):
        return VerificationReport(
            ok=False,
            claims=[],
            citation_precision=1.0,
            unsupported_claims=[],
            unauthorized_citations=[],
            hash_mismatches=[],
            missing_obligations=list(missing_obligations or []),
            abstain=False,
            confidence=0.55,
            status="incomplete_generation",
            warnings=["Answer appears truncated mid-generation"],
        )

    evidence = build_evidence_pack(evidence_rows)
    by_id = {e.evidence_id: e for e in evidence}
    claims = extract_claims_from_answer(answer, evidence)

    unsupported: list[str] = []
    unauthorized: list[str] = []
    hash_mismatches: list[str] = []
    valid_citations = 0
    total_citations = 0
    observed_supported = 0

    lower_answer = (answer or "").lower()
    soft_abstain_text = any(
        marker in lower_answer
        for marker in (
            "calibrated abstention",
            "insufficient evidence",
            "do not invent",
            "cannot determine",
            "abstain",
        )
    )

    for claim in claims:
        if claim.kind in {"recommendation", "assumption"}:
            cites_code = bool(scan_citations(claim.text or "", include_fences=True))
            states_existing = bool(_EXISTING_BEHAVIOR_RE.search(claim.text or ""))
            if not cites_code and not states_existing:
                claim.supported = True
                continue
        if not claim.evidence_ids:
            # If answer already abstains and no evidence, treat as supported abstention prose.
            if soft_abstain_text and not evidence:
                claim.supported = True
                claim.notes = "abstention_prose"
                continue
            claim.supported = False
            unsupported.append(claim.claim_id)
            continue

        ok = True
        for eid in claim.evidence_ids:
            total_citations += 1
            span = by_id.get(eid)
            if span is None:
                ok = False
                continue
            if not span.authorized:
                unauthorized.append(eid)
                ok = False
                continue
            if span.source_hash != source_hash(span.text):
                hash_mismatches.append(eid)
                ok = False
                continue
            # Quote check when provided.
            if claim.quotes:
                if not any(_quote_in_span(q, span.text) for q in claim.quotes):
                    claim.notes = "quote_mismatch"
                    if require_quotes:
                        ok = False
            elif require_quotes:
                claim.notes = "missing_quote"
                ok = False
            elif span.text and not _soft_entailment(claim.text, span.text):
                claim.notes = "weak_overlap"
                ok = False
            valid_citations += 1
        claim.supported = ok
        if ok and claim.kind == "observed":
            observed_supported += 1
        if not ok and claim.claim_id not in unsupported:
            unsupported.append(claim.claim_id)

    for claim in claims:
        if _unread_import_claim(claim.text, evidence_rows):
            claim.supported = False
            claim.notes = "unread_import_hop"
            if claim.claim_id not in unsupported:
                unsupported.append(claim.claim_id)

    citation_precision = (
        valid_citations / total_citations if total_citations else (1.0 if soft_abstain_text else 1.0)
    )
    missing = list(missing_obligations or [])

    # Abstain only when the repository cannot prove the answer.
    # Missing obligations with some linked evidence is a partial answer, not a full abstain.
    has_linked = any(c.evidence_ids for c in claims)
    abstain = False
    if not evidence:
        abstain = True
    elif (
        bool(unsupported)
        and observed_supported == 0
        and not has_linked
        and not soft_abstain_text
    ):
        abstain = True
    if soft_abstain_text and not evidence:
        abstain = True
    if citation_precision < min_citation_precision and total_citations > 0 and not has_linked and not evidence:
        abstain = True

    if abstain and not evidence:
        status = "insufficient_evidence"
    elif abstain:
        status = "verified_partial"
    elif missing:
        status = "verified_partial"
    elif unsupported:
        status = "verified_partial"
    else:
        status = "verified_complete"

    confidence = max(
        0.0,
        min(
            1.0,
            citation_precision
            * (1.0 - 0.15 * len(missing))
            * (0.85 if unsupported else 1.0)
            * (0.6 if abstain else 1.0),
        ),
    )
    warnings: list[str] = []
    if missing:
        warnings.append("Missing obligations: " + ", ".join(missing))
    if unauthorized:
        warnings.append("Unauthorized citations blocked")
    if hash_mismatches:
        warnings.append("Citation source-hash mismatch")

    ok = (
        not abstain
        and not unauthorized
        and not hash_mismatches
        and (citation_precision >= min_citation_precision or has_linked)
        and status == "verified_complete"
    )
    return VerificationReport(
        ok=ok,
        claims=claims,
        citation_precision=citation_precision,
        unsupported_claims=unsupported,
        unauthorized_citations=unauthorized,
        hash_mismatches=hash_mismatches,
        missing_obligations=missing,
        abstain=abstain,
        confidence=confidence,
        status=status,
        warnings=warnings,
    )


def _quote_in_span(quote: str, text: str) -> bool:
    q = " ".join((quote or "").split()).lower()
    t = " ".join((text or "").split()).lower()
    return bool(q) and q in t


def _unread_import_claim(claim_text: str, evidence_rows: list[dict[str, Any]] | None) -> bool:
    """Flag 'likely/not provided' claims when a read span already imported that hop."""
    from app.intelligence.cross_file import parse_js_import, parse_python_import

    text_l = (claim_text or "").lower()
    if not any(
        marker in text_l
        for marker in ("likely", "not provided", "not shown", "not in the evidence")
    ):
        return False
    stems: set[str] = set()
    has_relative = False
    for row in evidence_rows or []:
        channels = row.get("match_channels") or []
        if "read_file" not in channels and row.get("kind") != "file_read":
            continue
        body = str(row.get("chunk_text") or row.get("code") or row.get("text") or "")
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            js_ref = parse_js_import(stripped)
            if js_ref.is_relative:
                has_relative = True
            if js_ref.module_stem:
                stems.add(js_ref.module_stem.lower())
            for name in js_ref.imported_names:
                stems.add(name.lower())
            py_ref = parse_python_import(stripped)
            if py_ref.is_relative:
                has_relative = True
            for name in py_ref.imported_names:
                stems.add(name.lower())
    if any(stem in text_l for stem in stems if len(stem) >= 3):
        return True
    return has_relative and any(
        word in text_l for word in ("query key", "contract", "refresh", "key")
    )


def _overlap_ratio(claim: str, evidence_text: str) -> float:
    claim_tokens = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", claim)}
    evidence_tokens = {
        t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", evidence_text)
    }
    if not claim_tokens:
        return 0.0
    overlap = claim_tokens & evidence_tokens
    return len(overlap) / max(1, len(claim_tokens))


def _soft_entailment(claim: str, evidence_text: str) -> bool:
    """True when claim tokens are sufficiently represented in the evidence.

    Requires at least 4 qualifying tokens in the claim to avoid false positives
    from very short sentences; threshold raised to 0.25 to reduce noise matches.
    """
    claim_tokens = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", claim)}
    if len(claim_tokens) < 4:
        return False  # too few tokens for meaningful overlap comparison
    return _overlap_ratio(claim, evidence_text) >= 0.25
