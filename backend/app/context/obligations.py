"""Answer obligations — searchable checklist for compound code questions.

Canonical obligation schema for packing/verification/evaluation lives in
`app.intelligence.obligation_planner`. This module keeps chat/heuristic search-term
sanitization and grounding helpers used by ContextAssembler.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.intelligence.query_literals import extract_query_literals

# Only identifier-like / path-like / regex-like / package-like tokens may enter search.
_SEARCHABLE = re.compile(
    r"^(?:"
    r"[A-Za-z_][A-Za-z0-9_]{1,64}"  # ident
    r"|[a-zA-Z][\w]{0,24}(?:-[\w]{1,24}){1,4}"  # hyphen packages
    r"|[A-Za-z_][A-Za-z0-9_]*(?:[./][A-Za-z0-9_.{}-]+){0,8}"  # path-ish / routes
    r"|/[A-Za-z0-9_./{}-]{2,80}"  # absolute route
    r"|[a-zA-Z_][\w.]{0,48}(?::[a-zA-Z_][\w.-]{0,40}){1,3}"  # scope / DSL
    r"|regex:.+"
    r")$"
)

_PROSE_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "how",
        "what",
        "when",
        "where",
        "does",
        "with",
        "from",
        "into",
        "that",
        "this",
        "then",
        "than",
        "operation",
        "details",
        "mechanism",
        "update",
        "written",
        "gets",
        "full",
        "flow",
        "after",
        "before",
        "about",
        "using",
        "via",
        "over",
        "under",
        "cache",
        "payload",
        "signing",
        "revocation",
        "consent",
        "decision",
        "evaluate",
        "reevaluate",
        "re-evaluate",
        "redis",
        "pubsub",
        "pub/sub",
        "websocket",
        "sdk",
        "token",
        "tokens",
        "db",
        "database",
        "write",
        "signed",
        "push",
        "policy",
        "policies",
        "require",
        "required",
        "extension",
        "mobile",
        "ui",
        "trace",
        "next",
        "reject",
        "rejecting",
        "parsed",
        "parsing",
        "compared",
        "difference",
        "versus",
    }
)

# Too generic to count as sole obligation proof.
_GENERIC_PROOF = frozenset(
    {
        "status",
        "evaluate",
        "pending",
        "token",
        "tokens",
        "check",
        "cache",
        "channel",
        "broadcast",
        "publish",
        "sign",
        "revoke",
        "revoked",
        "policy",
        "parse",
        "parsed",
        "amount",
        "value",
        "data",
        "result",
        "error",
        "true",
        "false",
        "null",
        "string",
        "object",
        "array",
        "list",
        "dict",
        "map",
        "type",
        "name",
        "path",
        "file",
        "test",
        "tests",
        "demo",
        "config",
        "handler",
        "service",
        "manager",
        "client",
        "server",
        "request",
        "response",
        "post",
        "get",
        "put",
        "delete",
        "http",
        "api",
        "sdk",
        "node",
        "python",
        "js",
        "py",
    }
)


@dataclass(frozen=True)
class Obligation:
    id: str
    description: str
    search_terms: tuple[str, ...]
    path_hints: tuple[str, ...] = ()
    must_ground: bool = True
    proof_terms: tuple[str, ...] = ()
    min_proof_matches: int = 1
    role: str = "impl"  # impl | doc | either


@dataclass
class ObligationPlan:
    obligations: list[Obligation] = field(default_factory=list)
    source: str = "heuristic"  # heuristic | llm | hybrid
    intent: str = "impl"  # impl | compare | docs

    def all_search_queries(self, *, limit_per: int = 3, coverage_first: bool = True) -> list[str]:
        """Coverage-first: one term per obligation, then deepen.

        Ensures end-of-chain hops (WS/SDK/check) are searched before budget aborts.
        """
        out: list[str] = []
        seen: set[str] = set()

        def _add(term: str) -> None:
            key = term.lower()
            if not term or key in seen:
                return
            seen.add(key)
            out.append(term)

        if coverage_first:
            for obl in self.obligations:
                if obl.search_terms:
                    _add(obl.search_terms[0])
                elif obl.path_hints:
                    _add(obl.path_hints[0])

        for obl in self.obligations:
            for term in obl.search_terms[:limit_per]:
                _add(term)
            for hint in obl.path_hints[:2]:
                _add(hint)
        return out


def is_searchable_term(term: str) -> bool:
    cleaned = (term or "").strip()
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 120:
        return False
    if " " in cleaned:
        return False
    lower = cleaned.lower()
    if lower in _PROSE_STOP:
        return False
    # Reject multi-word prose that slipped through without spaces (underscored sentences)
    if cleaned.count("_") >= 3 and not any(c.isupper() for c in cleaned[1:]):
        parts = cleaned.split("_")
        if all(p.lower() in _PROSE_STOP or len(p) <= 2 for p in parts):
            return False
    return bool(_SEARCHABLE.match(cleaned))


def looks_like_code_term(term: str) -> bool:
    """True when a term has the shape of an identifier, path, or route.

    Plain English words ("stack", "framework", "project") are legitimate search
    terms but must never become mandatory proof: no codebase is required to
    contain the noun a question was phrased with.
    """
    t = (term or "").strip()
    if not t or " " in t:
        return False
    if any(ch in t for ch in "./:\\-{}"):
        return True
    if "_" in t:
        return True
    if any(c.isupper() for c in t[1:]):
        return True
    if t.isupper() and len(t) >= 3:
        return True
    return any(c.isdigit() for c in t)


def sanitize_search_terms(terms: list[str] | None, *, limit: int = 12) -> list[str]:
    """Keep only identifier/path/regex terms; drop English phrases."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in terms or []:
        # Split prose into candidate tokens.
        candidates = [raw.strip()]
        if " " in (raw or ""):
            candidates.extend(re.findall(r"[A-Za-z_/][A-Za-z0-9_./:{}-]{2,}", raw))
        for term in candidates:
            if not is_searchable_term(term):
                continue
            key = term.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(term)
            if len(out) >= limit:
                return out
    return out


def _obl(
    oid: str,
    description: str,
    terms: list[str],
    paths: list[str] | None = None,
    *,
    proof: list[str] | None = None,
    min_proof: int = 1,
    role: str = "impl",
    must_ground: bool = True,
) -> Obligation:
    search = tuple(sanitize_search_terms(terms, limit=8))
    proof_terms = tuple(sanitize_search_terms(proof, limit=8)) if proof is not None else ()
    return Obligation(
        id=oid,
        description=description,
        search_terms=search,
        path_hints=tuple(paths or ()),
        must_ground=must_ground,
        proof_terms=proof_terms,
        min_proof_matches=max(1, min_proof),
        role=role,
    )


_CHANGE_VERBS = frozenset(
    {
        "fix",
        "add",
        "save",
        "persist",
        "change",
        "modify",
        "implement",
        "refactor",
        "replace",
        "remove",
        "never",
        "missing",
        "broken",
        "doesn",
        "isn",
        "update",
        "correct",
        "repair",
        "solve",
        "resolve",
    }
)


def _looks_like_change(q: str) -> bool:
    """True when the query describes modifying existing code (CHANGE_EXISTING intent)."""
    return bool(set(re.split(r"\W+", q.lower())) & _CHANGE_VERBS)


def plan_obligations_heuristic(query: str) -> ObligationPlan:
    """Rule-based obligation plan for common multi-hop code questions."""
    q = (query or "").strip()
    ql = q.lower()
    obligations: list[Obligation] = []
    literals = extract_query_literals(q)
    pin = literals.pin_terms(limit=10)
    intent = "impl"
    if any(
        x in ql
        for x in (
            " vs ",
            "versus",
            "compare",
            "difference between",
            "when to use",
            "vs.",
        )
    ):
        intent = "compare"

    if not obligations:
        clauses = _split_clauses(q)
        if len(clauses) <= 1:
            terms = sanitize_search_terms(
                [*pin, *list(literals.packages), *list(literals.routes), *expansion_ident_guesses(q)],
                limit=10,
            )
            if terms:
                code_terms = [t for t in terms if looks_like_code_term(t)]
                obligations.append(
                    _obl(
                        "primary",
                        "Primary answer evidence",
                        terms,
                        [],
                        proof=code_terms[:4] or None,
                        must_ground=bool(code_terms),
                    )
                )
        else:
            for i, clause in enumerate(clauses[:6]):
                cl = extract_query_literals(clause)
                terms = sanitize_search_terms(
                    [
                        *cl.pin_terms(limit=6),
                        *list(cl.packages),
                        *list(cl.routes),
                        *expansion_ident_guesses(clause),
                    ],
                    limit=8,
                )
                if not terms:
                    terms = sanitize_search_terms(clause.split(), limit=6)
                if terms:
                    code_terms = [t for t in terms if looks_like_code_term(t)]
                    obligations.append(
                        _obl(
                            f"clause_{i+1}",
                            clause[:120],
                            terms,
                            [],
                            proof=code_terms[:3] or None,
                            must_ground=bool(code_terms),
                        )
                    )

    # Always attach literal pins as a soft obligation when present.
    if pin and not any(o.id == "literals" for o in obligations):
        obligations.append(
            Obligation(
                id="literals",
                description="Exact literals from the question",
                search_terms=tuple(sanitize_search_terms(pin, limit=8)),
                path_hints=(),
                must_ground=False,  # soft — do not fail-loud solely on pin miss
                proof_terms=tuple(sanitize_search_terms(pin, limit=6)),
                min_proof_matches=1,
                role="either",
            )
        )

    # Caller-sweep: for CHANGE-like queries that have code-identifier obligations,
    # add a soft secondary obligation so the iterative retrieval loop fans out to
    # call sites of the changed symbol via the existing obligation search machinery.
    # must_ground=False: populates evidence but does not block answerability.
    existing_code_terms = [
        t
        for o in obligations
        if o.must_ground
        for t in (list(o.proof_terms) or list(o.search_terms)[:3])
        if looks_like_code_term(t)
    ]
    if (
        _looks_like_change(q)
        and existing_code_terms
        and not any(o.id == "callers" for o in obligations)
    ):
        obligations.append(
            Obligation(
                id="callers",
                description="Call sites and usages of changed symbols",
                search_terms=tuple(sanitize_search_terms(existing_code_terms[:4], limit=4)),
                path_hints=(),
                must_ground=False,
                proof_terms=(),
                min_proof_matches=0,
                role="impl",
            )
        )

    relation = intent == "compare" or any(
        f" {token} " in f" {ql} "
        for token in ("vs", "vs.", "versus", "after", "before", "without", "across", "between")
    )
    if (
        (relation or len(existing_code_terms) >= 2)
        and existing_code_terms
        and not any(o.id == "consumers" for o in obligations)
    ):
        obligations.append(
            Obligation(
                id="consumers",
                description="Usages of named symbols in other files",
                search_terms=tuple(sanitize_search_terms(existing_code_terms[:4], limit=4)),
                path_hints=(),
                must_ground=True,
                proof_terms=(),
                min_proof_matches=1,
                role="impl",
            )
        )

    obligations = [o for o in obligations if o.search_terms]
    keep_ids = {"callers", "consumers", "literals"}
    special = [o for o in obligations if o.id in keep_ids]
    rest = [o for o in obligations if o.id not in keep_ids]
    obligations = (rest[: max(0, 10 - len(special))] + special)[:10]
    return ObligationPlan(obligations=obligations, source="heuristic", intent=intent)


def expansion_ident_guesses(text: str) -> list[str]:
    """Cheap guesses: snake/camel tokens and Verb_noun patterns from prose."""
    out: list[str] = []
    for m in re.finditer(r"\b([a-z]+(?:_[a-z0-9]+)+)\b", text or ""):
        out.append(m.group(1))
    for m in re.finditer(r"\b([a-z]+(?:[A-Z][a-z0-9]+)+)\b", text or ""):
        out.append(m.group(1))
    return out


def _split_clauses(query: str) -> list[str]:
    parts = re.split(
        r"[?\n]+|\bvs\.?\b|\bversus\b|\bafter\b|\bbefore\b|\bwithout\b|\bacross\b|\bbetween\b|\band\b|,",
        query or "",
        flags=re.IGNORECASE,
    )
    return [p.strip() for p in parts if len(p.strip()) > 8]


def _distinctive_terms(terms: tuple[str, ...] | list[str]) -> list[str]:
    out: list[str] = []
    for t in terms:
        lower = t.lower()
        # Paths/routes/DSL/hyphen packages are always distinctive enough.
        if (
            "/" in t
            or ":" in t
            or "-" in t
            or "." in t
            or t.isupper()
            or "_" in t
            or any(c.isupper() for c in t[1:])
        ):
            if lower not in _GENERIC_PROOF or ("/" in t or ":" in t or "-" in t):
                out.append(t)
            continue
        if lower not in _GENERIC_PROOF:
            out.append(t)
    return out


def ground_obligations(
    plan: ObligationPlan,
    hits: list[dict[str, Any]],
    *,
    pack: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return per-obligation grounding status with multi-predicate proof rules."""
    blob_parts: list[str] = []
    from app.intelligence.subject_grounding import hit_text_blob

    items: list[dict[str, Any]] = []
    for h in hits[:32]:
        items.append(h)
        blob_parts.append(hit_text_blob(h, include_kind=True))
    for zone in ("primary_evidence", "definitions", "related_evidence", "docs_claims"):
        for item in ((pack or {}).get(zone) or []):
            items.append(item)
            blob_parts.append(hit_text_blob(item, include_kind=True))
    blob = "\n".join(blob_parts).lower()

    def _files_with_term(term: str) -> set[str]:
        t = (term or "").lower()
        files: set[str] = set()
        if not t:
            return files
        for item in items:
            text = hit_text_blob(item, include_kind=True).lower()
            if t in text:
                path = str(item.get("file_path") or "").replace("\\", "/")
                if path:
                    files.add(path)
        return files

    grounded: list[dict[str, Any]] = []
    uncovered: list[dict[str, Any]] = []
    for obl in plan.obligations:
        if not obl.must_ground:
            continue
        proof_pool = obl.proof_terms or obl.search_terms
        distinctive = _distinctive_terms(proof_pool)
        if not distinctive:
            distinctive = list(proof_pool)
        matched_terms = [t for t in distinctive if t.lower() in blob]
        # Also record generic matches for diagnostics only.
        weak_matches = [
            t for t in proof_pool if t.lower() in blob and t not in matched_terms
        ]
        path_hit = any(p.lower() in blob for p in obl.path_hints)
        need = max(1, int(obl.min_proof_matches))
        ok = len(matched_terms) >= need
        # Path hint alone is insufficient unless at least one distinctive term also hits.
        if not ok and path_hit and matched_terms:
            ok = True
        # Doc-role obligations may ground via path + any term.
        if not ok and obl.role == "doc" and (path_hit or matched_terms or weak_matches):
            ok = True
        if obl.id in {"callers", "consumers"}:
            ok = any(len(_files_with_term(t)) >= 2 for t in (matched_terms or distinctive)[:4])
        entry = {
            "id": obl.id,
            "description": obl.description,
            "matched_terms": matched_terms[:6],
            "weak_matches": weak_matches[:4],
            "path_hit": path_hit,
            "role": obl.role,
            "min_proof_matches": need,
        }
        if ok:
            grounded.append(entry)
        else:
            uncovered.append(entry)

    must = [o for o in plan.obligations if o.must_ground]
    # With no mandatory hops there is nothing mechanical to prove, so the
    # checklist must not decide answerability -- it defers to the judge rather
    # than reporting a failure it never actually tested.
    authoritative = bool(must)
    answerable = len(uncovered) == 0 if authoritative else True
    if must and not evidence_blob_has_impl(hits, pack) and plan.intent != "compare":
        # Pure docs/landing cannot fully answer impl obligations.
        if answerable:
            answerable = False
            uncovered.append(
                {
                    "id": "impl_evidence",
                    "description": "Implementation evidence required",
                    "matched_terms": [],
                    "path_hit": False,
                }
            )
    missing_terms: list[str] = []
    for u in uncovered:
        for obl in plan.obligations:
            if obl.id == u["id"]:
                missing_terms.extend(list(obl.proof_terms or obl.search_terms)[:4])
                break
    followups = sanitize_search_terms(missing_terms, limit=12)
    hop_total = len(must)
    hop_grounded = len(grounded)
    return {
        "answerable": answerable,
        "authoritative": authoritative,
        "grounded_obligations": grounded,
        "uncovered_obligations": uncovered,
        "grounded_entities": [t for g in grounded for t in g.get("matched_terms") or []][:12],
        "missing_entities": sanitize_search_terms(missing_terms, limit=12),
        "followup_searches": followups,
        "hop_total": hop_total,
        "hop_grounded": hop_grounded,
        "hop_ratio": (hop_grounded / hop_total) if hop_total else 1.0,
        "reason": (
            "uncovered_obligations"
            if not answerable
            else ("all_obligations_grounded" if authoritative else "no_mandatory_hops")
        ),
        "source": "obligation_grounding",
        "intent": plan.intent,
    }


_BUILD_VERB_RE = re.compile(
    r"\b(implement|add|create|build|introduce|set ?up|scaffold|write a new)\b", re.IGNORECASE
)


def looks_like_new_feature(query: str, query_class: str, answer: dict[str, Any]) -> bool:
    """True when the query reads as "build something new" and nothing was
    actually verified against real evidence.
    """
    if query_class not in {"feature", "general"}:
        return False
    if not _BUILD_VERB_RE.search(query or ""):
        return False
    source = answer.get("source")
    if source in {"obligation_grounding", "obligation+llm"}:
        grounded = answer.get("grounded_obligations") or []
        uncovered = answer.get("uncovered_obligations") or []
        total = len(grounded) + len(uncovered)
        return total > 0 and (len(grounded) == 0 or len(uncovered) / total >= 0.5)
    if source == "heuristic":
        return not extract_query_literals(query).pin_terms(limit=1)
    return False


_CODE_EXTENSIONS = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".rb",
    ".php",
    ".c",
    ".cpp",
    ".h",
    ".cs",
    ".kt",
    ".swift",
    ".scala",
)


def evidence_blob_has_impl(hits: list[dict[str, Any]], pack: dict[str, Any] | None = None) -> bool:
    entries: list[tuple[str, str]] = []
    for h in hits[:16]:
        entries.append(((h.get("file_path") or "").lower(), (h.get("kind") or "").lower()))
    for zone in ("primary_evidence", "definitions"):
        for item in ((pack or {}).get(zone) or []):
            entries.append(((item.get("file_path") or "").lower(), (item.get("kind") or "").lower()))
    impl_needles = ("/backend/", "/packages/", "/src/", "/lib/")
    doc_needles = ("/docs/", "readme", "testing_guide", "/landing/", "/demo", "/demos/")
    has_impl = False
    saw_non_doc = False
    for path, kind in entries:
        if not path:
            continue
        if any(n in path for n in doc_needles):
            continue
        saw_non_doc = True
        if any(n in path for n in impl_needles):
            has_impl = True
        elif path.endswith(_CODE_EXTENSIONS) or kind in {"function", "method", "class", "constant"}:
            has_impl = True
    return has_impl and saw_non_doc
