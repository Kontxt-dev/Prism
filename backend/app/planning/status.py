"""Stream status labels for the enhance planning loop."""

from __future__ import annotations

STATUS_EXPLORING = "exploring"
STATUS_LOCATING = "locating"
STATUS_REASONING = "reasoning"
STATUS_QUESTIONING = "questioning"
STATUS_COMPOSING = "composing"
STATUS_READY = "ready"
STATUS_FAILED = "failed"

USER_STATUS_COPY = {
    STATUS_EXPLORING: "understanding codebase",
    STATUS_LOCATING: "locating files",
    STATUS_REASONING: "reasoning about architecture",
    STATUS_QUESTIONING: "waiting for your decision",
    STATUS_COMPOSING: "composing prompt",
    STATUS_READY: "ready",
    STATUS_FAILED: "failed",
}
