"""WebSocket manager stub for revocation fan-out."""

CHANNEL = "revocations"


def broadcast_revocation_payload(payload: dict) -> None:
    """Push signed revocation to connected SDK clients."""
    _ = (CHANNEL, payload)
