"""Minimal revocation flow stubs for architecture goldens."""

from enum import Enum


class TokenStatus(Enum):
    active = "active"
    revoked = "revoked"


REVOCATION_KID = "revocation-v1"
CHANNEL = "revocations"


def revoke_token(token_id: str, db) -> None:
    """Persist DB write when a token is revoked."""
    db.execute(
        "UPDATE tokens SET status = :status WHERE id = :id",
        {"status": TokenStatus.revoked.value, "id": token_id},
    )
    payload = sign_revocation(token_id)
    publish_revocation(payload)


def _canonical_payload(token_id: str) -> dict:
    return {"token_id": token_id, "kid": REVOCATION_KID, "channel": CHANNEL}


def sign_revocation(token_id: str) -> dict:
    """What is signed in the revocation payload."""
    body = _canonical_payload(token_id)
    body["sig"] = f"sig:{token_id}:{REVOCATION_KID}"
    return body


def publish_revocation(payload: dict) -> None:
    """Redis pub/sub fan-out of revocation."""
    start_revocation_subscriber()
    # publish to CHANNEL
    _ = (CHANNEL, payload)


def start_revocation_subscriber() -> None:
    pass


def broadcast_revocation_payload(payload: dict) -> None:
    """WebSocket push so SDK can update revokedTokens cache."""
    _ = payload
