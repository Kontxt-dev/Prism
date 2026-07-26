"""Policy evaluator stub that emits pending_consent."""


def evaluate(action: str, context: dict) -> dict:
    if context.get("require_consent"):
        return {
            "status": "pending_consent",
            "request": create_consent_request(action, context),
        }
    return {"status": "allow"}


def create_consent_request(action: str, context: dict) -> dict:
    return {"action": action, "pending_consent": True, "context": context}


def require_consent_gate(action: str, context: dict) -> dict:
    context = dict(context or {})
    context["require_consent"] = True
    return evaluate(action, context)
