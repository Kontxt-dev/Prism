"""Answer obligations — searchable checklist for compound code questions."""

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

    # --- Revocation / token lifecycle (include route + final check hop) ---
    if any(
        t in ql
        for t in (
            "revok",
            "revocation",
            "pub/sub",
            "pubsub",
            "redis",
            "websocket",
            "web socket",
        )
    ) and any(t in ql for t in ("token", "revok", "sdk", "cache", "sign", "check")):
        obligations.extend(
            [
                _obl(
                    "revoke_route",
                    "HTTP revoke entrypoint / route handler",
                    [
                        "/tokens/revoke",
                        "tokens/revoke",
                        "revoke_token",
                        *list(literals.routes)[:3],
                    ],
                    ["tokens.py", "router", "routes"],
                    proof=["revoke_token", "/tokens/revoke", "tokens/revoke"],
                    min_proof=1,
                ),
                _obl(
                    "revoke_db",
                    "DB write when token is revoked",
                    ["revoke_token", "TokenStatus.revoked", "revoked"],
                    ["token_service", "tokens.py"],
                    proof=["revoke_token", "TokenStatus.revoked"],
                    min_proof=1,
                ),
                _obl(
                    "revoke_sign",
                    "What is signed in the revocation payload",
                    [
                        "sign_revocation",
                        "revocation_signing",
                        "_canonical_payload",
                        "REVOCATION_KID",
                    ],
                    ["revocation_signing"],
                    proof=["sign_revocation", "_canonical_payload", "REVOCATION_KID"],
                    min_proof=1,
                ),
                _obl(
                    "revoke_redis",
                    "Redis pub/sub fan-out of revocation",
                    [
                        "publish_revocation",
                        "start_revocation_subscriber",
                        "CHANNEL",
                        "revocations",
                    ],
                    ["revocation_pubsub", "ws_manager"],
                    proof=["publish_revocation", "start_revocation_subscriber", "revocations"],
                    min_proof=1,
                ),
                _obl(
                    "revoke_ws_sdk",
                    "WebSocket push updating SDK cache",
                    [
                        "broadcast_revocation_payload",
                        "onRevoked",
                        "revokedTokens",
                        "verifyRevocationPayload",
                        "verify_revocation",
                    ],
                    ["websocket.js", "enforcement.js", "ws_manager"],
                    proof=[
                        "broadcast_revocation_payload",
                        "onRevoked",
                        "revokedTokens",
                        "verifyRevocationPayload",
                    ],
                    min_proof=1,
                ),
            ]
        )
        if any(t in ql for t in ("check", "reject", "next ", "sdk")):
            obligations.append(
                _obl(
                    "revoke_check",
                    "SDK check() rejects after revocation",
                    [
                        "revokedTokens",
                        "token_revoked",
                        "check",
                        "Enforcement.check",
                        "enforcement.js",
                    ],
                    ["enforcement.js", "enforcement.py", "policy"],
                    proof=["revokedTokens", "token_revoked", "Enforcement.check"],
                    min_proof=1,
                )
            )

    # --- Consent / require_consent flow ---
    if "consent" in ql or "require_consent" in ql:
        obligations.extend(
            [
                _obl(
                    "consent_evaluate",
                    "evaluate path for require_consent",
                    ["require_consent", "create_consent_request", "pending_consent"],
                    ["evaluator.py", "policy_service"],
                    proof=["require_consent", "create_consent_request", "pending_consent"],
                    min_proof=1,
                ),
                _obl(
                    "consent_delivery",
                    "UI delivery to extension/mobile",
                    [
                        "consent/ws",
                        "consent_request",
                        "send_consent_push",
                        "broadcast",
                    ],
                    ["consent", "service-worker", "browser-extension"],
                    proof=["consent_request", "send_consent_push", "consent/ws"],
                    min_proof=1,
                ),
                _obl(
                    "consent_decision",
                    "POST consent decision handler + storage",
                    [
                        "submit_consent_decision",
                        "set_decision",
                        "ConsentDecision",
                        "/consent/decision",
                        "DECISION_PATH",
                    ],
                    ["consent.py", "consent_manager"],
                    proof=["submit_consent_decision", "set_decision", "ConsentDecision"],
                    min_proof=1,
                ),
                _obl(
                    "consent_reeval",
                    "Re-evaluate after decision (or absence of consumption)",
                    ["pending_consent", "require_consent", "set_decision"],
                    ["evaluator.py", "consent"],
                    proof=["pending_consent", "require_consent", "set_decision"],
                    min_proof=1,
                ),
            ]
        )

    # --- Package / SDK comparison ---
    if intent == "compare" or (
        ("ref-sdk" in ql or "ref_sdk" in ql)
        and ("enforcement" in ql or "sdk" in ql)
    ):
        intent = "compare"
        pkgs = list(literals.packages) or ["ref-sdk-node", "ref-sdk-py"]
        obligations.extend(
            [
                _obl(
                    "sdk_enforcement",
                    "Enforcement SDK check/policy implementation",
                    [
                        "Enforcement",
                        "check_policy",
                        "checkPolicy",
                        "Enforcement.check",
                        "alloist_enforce",
                    ],
                    ["enforcement", "packages/enforcement", "enforcement_py"],
                    proof=["Enforcement", "check_policy", "checkPolicy", "alloist_enforce"],
                    min_proof=1,
                ),
                _obl(
                    "sdk_ref",
                    "Reference / verify SDK implementation",
                    [*pkgs, "verify", "verifyToken", "verify_token", "RefSdk"],
                    ["ref-sdk", "ref_sdk"],
                    proof=[*pkgs, "verifyToken", "verify_token"],
                    min_proof=1,
                ),
                _obl(
                    "sdk_intent_docs",
                    "When to use enforcement vs ref-sdk (docs OK)",
                    [*pkgs, "README", "enforcement"],
                    ["README.md", "readme"],
                    proof=[*pkgs, "enforcement"],
                    min_proof=1,
                    role="doc",
                    must_ground=False,
                ),
            ]
        )

    # --- Condition DSL parse + evaluate ---
    if any(
        t in ql
        for t in (
            "condition",
            "metadata.",
            ":gt:",
            ":lt:",
            ":eq:",
            "amount:gt",
            "parse_condition",
            "evaluate_conditions",
        )
    ) or literals.conditions:
        cond_pins = list(literals.conditions)[:4] or list(literals.scopes)[:4]
        dotted = list(literals.dotted_fields)[:3]
        obligations.extend(
            [
                _obl(
                    "cond_parse",
                    "Parse condition DSL into structured form",
                    [
                        "parse_condition",
                        "parseCondition",
                        *cond_pins,
                        *dotted,
                    ],
                    ["cli", "parser", "conditions"],
                    proof=["parse_condition", "parseCondition", *cond_pins[:2]],
                    min_proof=1,
                ),
                _obl(
                    "cond_eval",
                    "Evaluate parsed conditions against metadata",
                    [
                        "evaluate_conditions",
                        "evaluateConditions",
                        "_get_nested",
                        "get_nested",
                        *dotted,
                    ],
                    ["evaluator.py", "evaluator"],
                    proof=["evaluate_conditions", "evaluateConditions", "_get_nested"],
                    min_proof=1,
                ),
            ]
        )

    # --- Generic action→scope / mapping ---
    if ("map" in ql or "mapping" in ql) and (
        "scope" in ql or "action" in ql or ":" in q or any(":" in t for t in pin)
    ):
        obligations.append(
            _obl(
                "action_scope_map",
                "Action name to required scope mapping",
                ["ACTION_SCOPE_MAP", "check_policy", "checkPolicy", *pin],
                ["policy.py", "policy.js", "enforcement"],
                proof=["ACTION_SCOPE_MAP", "check_policy", "checkPolicy"],
                min_proof=1,
            )
        )

    # If no domain template matched, build obligations from clauses + literals.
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

    # Deduplicate empty-term obligations
    obligations = [o for o in obligations if o.search_terms]
    return ObligationPlan(obligations=obligations[:10], source="heuristic", intent=intent)


def expansion_ident_guesses(text: str) -> list[str]:
    """Cheap guesses: snake/camel tokens and Verb_noun patterns from prose."""
    out: list[str] = []
    for m in re.finditer(r"\b([a-z]+(?:_[a-z0-9]+)+)\b", text or ""):
        out.append(m.group(1))
    for m in re.finditer(r"\b([a-z]+(?:[A-Z][a-z0-9]+)+)\b", text or ""):
        out.append(m.group(1))
    # Map common verbs to symbol prefixes
    lower = (text or "").lower()
    if "revok" in lower:
        out.extend(["revoke_token", "sign_revocation", "publish_revocation", "revokedTokens"])
    if "sign" in lower and "revok" in lower:
        out.extend(["sign_revocation", "_canonical_payload"])
    if "consent" in lower:
        out.extend(["create_consent_request", "set_decision", "submit_consent_decision"])
    if "websocket" in lower or "web socket" in lower:
        out.extend(["broadcast_revocation_payload", "onRevoked", "revokedTokens"])
    if "redis" in lower or "pub/sub" in lower or "pubsub" in lower:
        out.extend(["publish_revocation", "start_revocation_subscriber"])
    if "check()" in lower or " check" in lower:
        out.extend(["revokedTokens", "token_revoked", "Enforcement.check"])
    if "condition" in lower or ":gt:" in lower or "metadata." in lower:
        out.extend(["parse_condition", "evaluate_conditions", "_get_nested"])
    if "ref-sdk" in lower or "ref_sdk" in lower:
        out.extend(["ref-sdk-node", "ref-sdk-py", "verifyToken"])
    return out


def _split_clauses(query: str) -> list[str]:
    parts = re.split(r"[?\n]+|\band\b|,", query or "", flags=re.IGNORECASE)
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
    for h in hits[:32]:
        blob_parts.append(
            " ".join(
                str(h.get(k) or "")
                for k in (
                    "qualified_name",
                    "name",
                    "file_path",
                    "signature",
                    "chunk_text",
                    "body_snippet",
                    "summary",
                    "kind",
                )
            )
        )
    for zone in ("primary_evidence", "definitions", "related_evidence", "docs_claims"):
        for item in ((pack or {}).get(zone) or []):
            blob_parts.append(
                " ".join(
                    str(item.get(k) or "")
                    for k in ("qualified_name", "file_path", "chunk_text", "signature", "kind")
                )
            )
    blob = "\n".join(blob_parts).lower()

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
