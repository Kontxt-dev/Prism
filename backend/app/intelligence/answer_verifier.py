"""Claim ledger + mechanical citation / entailment verification."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any


_CITATION_RE = re.compile(
    r"(?P<path>[\w./\\-]+\.\w+):(?P<start>\d+)(?:-(?P<end>\d+))?"
)


@dataclass
class EvidenceSpan:
    evidence_id: str
    path: str
    start_line: int
    end_line: int
    text: str
    source_hash: str
    repository_id: str | None = None
    snapshot_id: str | None = None
    authorized: bool = True


@dataclass
class Claim:
    claim_id: str
    text: str
    kind: str  # observed|inferred|assumption|recommendation
    evidence_ids: list[str] = field(default_factory=list)
    supported: bool | None = None
    notes: str | None = None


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
            "warnings": self.warnings,
        }


def make_evidence_id(path: str, start: int, end: int, text: str) -> str:
    digest = hashlib.sha256(f"{path}:{start}:{end}:{text}".encode()).hexdigest()[:16]
    return f"e_{digest}"


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_evidence_pack(rows: list[dict[str, Any]]) -> list[EvidenceSpan]:
    spans: list[EvidenceSpan] = []
    for row in rows:
        path = str(row.get("file_path") or row.get("path") or "")
        if not path:
            continue
        start = int(row.get("start_line") or row.get("line") or 1)
        end = int(row.get("end_line") or start)
        text = str(row.get("text") or row.get("preview") or row.get("body") or "")
        eid = str(row.get("evidence_id") or make_evidence_id(path, start, end, text))
        spans.append(
            EvidenceSpan(
                evidence_id=eid,
                path=path,
                start_line=start,
                end_line=end,
                text=text,
                source_hash=str(row.get("source_hash") or source_hash(text)),
                repository_id=str(row.get("project_id") or row.get("repository_id") or "")
                or None,
                snapshot_id=row.get("snapshot_id"),
                authorized=bool(row.get("authorized", True)),
            )
        )
    return spans


def extract_claims_from_answer(answer: str, evidence: list[EvidenceSpan]) -> list[Claim]:
    """Lightweight claim extraction: sentences that mention a path citation."""
    claims: list[Claim] = []
    by_path = {e.path.replace("\\", "/"): e for e in evidence}
    sentences = re.split(r"(?<=[.!?])\s+", answer or "")
    for idx, sentence in enumerate(sentences):
        if len(sentence.strip()) < 20:
            continue
        cites = list(_CITATION_RE.finditer(sentence))
        evidence_ids: list[str] = []
        for match in cites:
            path = match.group("path").replace("\\", "/")
            span = by_path.get(path)
            if span:
                evidence_ids.append(span.evidence_id)
        kind = "observed" if evidence_ids else "inferred"
        if any(w in sentence.lower() for w in ("should", "recommend", "consider")):
            kind = "recommendation"
        elif any(w in sentence.lower() for w in ("assume", "probably", "likely")):
            kind = "assumption"
        claims.append(
            Claim(
                claim_id=f"c{idx+1}",
                text=sentence.strip(),
                kind=kind,
                evidence_ids=evidence_ids,
            )
        )
    return claims


def verify_answer(
    *,
    answer: str,
    evidence_rows: list[dict[str, Any]],
    missing_obligations: list[str] | None = None,
    min_citation_precision: float = 0.98,
) -> VerificationReport:
    evidence = build_evidence_pack(evidence_rows)
    by_id = {e.evidence_id: e for e in evidence}
    claims = extract_claims_from_answer(answer, evidence)

    unsupported: list[str] = []
    unauthorized: list[str] = []
    hash_mismatches: list[str] = []
    valid_citations = 0
    total_citations = 0

    for claim in claims:
        if claim.kind in {"recommendation", "assumption"}:
            claim.supported = True
            continue
        if not claim.evidence_ids:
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
            # Mechanical quote check: claim should share a non-trivial token with span.
            if span.text and not _soft_entailment(claim.text, span.text):
                # Not a hard fail — mark note, still count citation path validity.
                claim.notes = "weak_overlap"
            if span.source_hash != source_hash(span.text):
                hash_mismatches.append(eid)
                ok = False
            else:
                valid_citations += 1
        claim.supported = ok
        if not ok and claim.claim_id not in unsupported:
            unsupported.append(claim.claim_id)

    citation_precision = (
        valid_citations / total_citations if total_citations else 1.0
    )
    missing = list(missing_obligations or [])
    abstain = bool(missing) or citation_precision < min_citation_precision or (
        bool(unsupported) and not any(c.supported for c in claims if c.kind == "observed")
    )
    confidence = max(
        0.0,
        min(
            1.0,
            citation_precision * (1.0 - 0.15 * len(missing)) * (0.85 if unsupported else 1.0),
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
        and citation_precision >= min_citation_precision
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
        warnings=warnings,
    )


def _soft_entailment(claim: str, evidence_text: str) -> bool:
    claim_tokens = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", claim)}
    evidence_tokens = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", evidence_text)}
    if not claim_tokens:
        return True
    overlap = claim_tokens & evidence_tokens
    return len(overlap) / max(1, len(claim_tokens)) >= 0.15
