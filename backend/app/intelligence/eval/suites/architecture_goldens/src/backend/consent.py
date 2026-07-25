"""Consent evaluation stubs for architecture goldens."""

DECISION_PATH = "/consent/decision"


def evaluate(action: str, context: dict) -> dict:
    """evaluate path for require_consent."""
    if context.get("require_consent"):
        req = create_consent_request(action, context)
        return {"status": "pending_consent", "request": req}
    return {"status": "allow"}


def create_consent_request(action: str, context: dict) -> dict:
    return {"action": action, "pending_consent": True, "context": context}


def send_consent_push(request: dict) -> None:
    """UI delivery to extension/mobile."""
    _ = request


class ConsentDecision:
    approved = "approved"
    denied = "denied"


def set_decision(request_id: str, decision: str) -> None:
    """Store consent decision (does not auto-consume prior approval on re-eval)."""
    _ = (request_id, decision, ConsentDecision.approved)


def submit_consent_decision(request_id: str, decision: str) -> dict:
    """POST /consent/decision handler."""
    set_decision(request_id, decision)
    return {"ok": True, "path": DECISION_PATH}
