"""Stack-less log enrichment: substitute structure + evidence quality.

When logs lack stack frames, recover grounding from route/status/exception/
logger and service_map code-path hints — without dumping raw bodies into the pack.
"""

from __future__ import annotations

import re
from typing import Any, Literal

EvidenceQuality = Literal["strong", "moderate", "weak"]

# Hostnames, IPs, long hex ids — high-cardinality noise in unstructured messages.
_HOST_RE = re.compile(
    r"\b(?:ip-\d+-\d+-\d+-\d+|i-[0-9a-f]{8,}|[a-z0-9-]+\.internal)\b",
    re.I,
)
_IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)
_HEX_ID_RE = re.compile(r"\b[0-9a-f]{16,}\b", re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# logger.name / dotted module → path-ish hint
_LOGGER_MODULE_RE = re.compile(
    r"\b([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*){1,6})\b",
    re.I,
)
_LOGGER_NOISE = frozenset(
    {
        "com.fasterxml",
        "org.springframework",
        "org.apache",
        "java.lang",
        "javax.servlet",
        "kotlin.",
        "scala.",
    }
)


def message_fingerprint(message: str) -> str:
    """Collapse high-cardinality tokens so unstructured lines still cluster."""
    text = str(message or "")
    text = _UUID_RE.sub("<uuid>", text)
    text = _HEX_ID_RE.sub("<hex>", text)
    text = _EMAIL_RE.sub("<email>", text)
    text = _HOST_RE.sub("<host>", text)
    text = _IP_RE.sub("<ip>", text)
    text = re.sub(r"\b\d+\b", "<n>", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text[:200]


def assess_evidence_quality(card: dict[str, Any]) -> EvidenceQuality:
    """How well this card can ground a code/RCA answer."""
    has_stack = bool(card.get("stack_preview") or card.get("top_file"))
    has_route = bool(card.get("route"))
    has_exception = bool(card.get("exception_type"))
    has_status = bool(card.get("status_code"))
    has_corr = bool(card.get("trace_id") or card.get("request_id"))
    has_logger = bool(card.get("logger"))
    msg = str(card.get("message") or "")
    msg_ok = len(msg.strip()) >= 12

    if has_stack and (has_exception or msg_ok):
        return "strong"
    if has_stack or (has_route and has_status) or (has_exception and msg_ok):
        return "moderate"
    if has_route or has_exception or has_corr or has_logger or msg_ok:
        return "moderate" if (has_route or has_exception or has_logger) else "weak"
    return "weak"


def enrich_stackless_card(card: dict[str, Any]) -> dict[str, Any]:
    """Fill substitute fields and attach evidence_quality (idempotent)."""
    out = dict(card)
    # Pull logger from title/message when metadata missed it.
    if not out.get("logger"):
        blob = " ".join(
            str(p)
            for p in (out.get("title"), out.get("message"), out.get("service"))
            if p
        )
        logger = _guess_logger(blob)
        if logger:
            out["logger"] = logger
    # Soft top_file from logger module when no stack.
    if not out.get("top_file") and out.get("logger"):
        hint = logger_to_path_hint(str(out["logger"]))
        if hint and ("/" in hint or hint.endswith((".py", ".ts", ".js", ".go"))):
            out["top_file"] = hint
    out["evidence_quality"] = assess_evidence_quality(out)
    return out


def logger_to_path_hint(logger: str) -> str | None:
    """checkout.payment.Charge → checkout/payment (directory-ish hint)."""
    name = (logger or "").strip().strip(".")
    if not name or "." not in name:
        return None
    low = name.lower()
    if any(low.startswith(n.rstrip(".")) or n.rstrip(".") in low for n in _LOGGER_NOISE):
        return None
    parts = [p for p in name.split(".") if p and p.lower() not in {"com", "org", "net", "io"}]
    if len(parts) < 2:
        return None
    # Drop trailing CamelCase class-like segment for a directory hint.
    if parts[-1][:1].isupper() and len(parts) > 2:
        parts = parts[:-1]
    return "/".join(parts[:4])


def _guess_logger(blob: str) -> str | None:
    for m in _LOGGER_MODULE_RE.finditer(blob or ""):
        cand = m.group(1)
        low = cand.lower()
        if any(low.startswith(n) for n in _LOGGER_NOISE):
            continue
        if cand.count(".") >= 1:
            return cand
    return None


def path_hints_from_service_entry(entry: dict[str, Any] | None) -> list[str]:
    """Read default_paths / paths / code_paths and route_map values from a service_map entry."""
    if not isinstance(entry, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if isinstance(raw, (list, tuple)):
            for item in raw:
                _add(item)
            return
        path = str(raw or "").replace("\\", "/").strip().strip("/")
        if not path or path in seen:
            return
        if path.startswith("http"):
            return
        seen.add(path)
        out.append(path)

    for key in ("default_paths", "paths", "code_paths"):
        _add(entry.get(key))
    route_map = entry.get("route_map")
    if isinstance(route_map, dict):
        for val in route_map.values():
            _add(val)
    return out


def path_hints_for_services(
    service_map: dict[str, Any] | None,
    *,
    services: list[str],
    routes: list[str] | None = None,
) -> list[str]:
    """Collect code path hints for matched services (+ optional route_map hits)."""
    smap = service_map if isinstance(service_map, dict) else {}
    if not smap:
        return []
    hints: list[str] = []
    seen: set[str] = set()
    routes = [str(r) for r in (routes or []) if r]

    def _extend(paths: list[str]) -> None:
        for p in paths:
            if p not in seen:
                seen.add(p)
                hints.append(p)

    for svc in services:
        key = str(svc).strip()
        entry = smap.get(key) or smap.get(key.lower())
        if not isinstance(entry, dict):
            for map_key, val in smap.items():
                if not isinstance(val, dict):
                    continue
                if key.lower() in str(map_key).lower() or str(map_key).lower() in key.lower():
                    entry = val
                    break
        if not isinstance(entry, dict):
            continue
        _extend(path_hints_from_service_entry(entry))
        route_map = entry.get("route_map")
        if isinstance(route_map, dict) and routes:
            for route in routes:
                for map_route, path in route_map.items():
                    if str(map_route).lower() in route.lower() or route.lower() in str(
                        map_route
                    ).lower():
                        _extend([str(path)])
    return hints


def path_hints_from_cards(
    cards: list[dict[str, Any]],
    *,
    service_map: dict[str, Any] | None = None,
) -> list[str]:
    """Union of logger-derived paths + service_map hints from card services/routes."""
    services = []
    routes = []
    logger_hints: list[str] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        svc = card.get("service")
        if svc and str(svc) not in services:
            services.append(str(svc))
        route = card.get("route")
        if route and str(route) not in routes:
            routes.append(str(route))
        if card.get("logger"):
            hint = logger_to_path_hint(str(card["logger"]))
            if hint:
                logger_hints.append(hint)
        elif card.get("top_file") and not card.get("stack_preview"):
            # Already a soft hint from enrich_stackless_card
            logger_hints.append(str(card["top_file"]))
    mapped = path_hints_for_services(
        service_map, services=services, routes=routes
    )
    out: list[str] = []
    seen: set[str] = set()
    for p in logger_hints + mapped:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out
