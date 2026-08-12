from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.work.adapters.base import NormalizedWorkEntity

# Subtypes that carry no real conversational content — channel membership
# churn, topic/purpose edits, pins, reminders. Stripped before concatenation
# so they don't dilute a thread's signal.
_SYSTEM_SUBTYPES = {
    "channel_join",
    "channel_leave",
    "channel_topic",
    "channel_purpose",
    "channel_name",
    "channel_archive",
    "channel_unarchive",
    "pinned_item",
    "unpinned_item",
    "reminder_add",
}

_TITLE_MAX_CHARS = 120


def _message_own_text(message: dict[str, Any]) -> str:
    """Extract a single Slack message's own text — one lookup, no
    double-processing. Slack messages are flat key/value dicts (no nested
    block tree to walk), so this is deliberately a single-field read."""
    if message.get("subtype") in _SYSTEM_SUBTYPES:
        return ""
    text = (message.get("text") or "").strip()
    return text


def _format_message(message: dict[str, Any], *, user_names: dict[str, str] | None = None) -> str:
    text = _message_own_text(message)
    if not text:
        return ""
    user_id = message.get("user") or message.get("bot_id") or ""
    names = user_names or {}
    display = names.get(user_id, user_id) or "unknown"
    ts = message.get("ts")
    time_label = ""
    if ts:
        try:
            time_label = datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            time_label = ""
    prefix = f"[{display}" + (f", {time_label}]" if time_label else "]")
    return f"{prefix} {text}"


def _thread_to_text(
    parent: dict[str, Any],
    replies: list[dict[str, Any]],
    *,
    user_names: dict[str, str] | None = None,
) -> str:
    """Flatten a thread (parent + replies) into plain text, one message per
    line, in one unambiguous pass over `[parent] + replies`. Slack threads
    are flat — no nested-children recursion is needed here, unlike Notion's
    block tree, so there's no risk of the double-processing bug that hit
    `_adf_to_text` earlier this session."""
    lines: list[str] = []
    for message in [parent, *replies]:
        if not isinstance(message, dict):
            continue
        formatted = _format_message(message, user_names=user_names)
        if formatted:
            lines.append(formatted)
    return "\n".join(lines).strip()


def _thread_title(parent: dict[str, Any], *, channel_name: str) -> str:
    text = _message_own_text(parent)
    if text:
        return text[:_TITLE_MAX_CHARS]
    return f"#{channel_name} thread"


class SlackNormalizer:
    def normalize_thread(
        self,
        parent: dict[str, Any],
        replies: list[dict[str, Any]],
        *,
        channel_id: str,
        channel_name: str,
        workspace_id: str,
        user_names: dict[str, str] | None = None,
    ) -> NormalizedWorkEntity:
        thread_ts = parent.get("thread_ts") or parent.get("ts") or ""
        title = _thread_title(parent, channel_name=channel_name)
        body_raw = _thread_to_text(parent, replies, user_names=user_names)

        latest_ts = thread_ts
        for message in [parent, *replies]:
            message_ts = message.get("ts")
            if message_ts and str(message_ts) > str(latest_ts):
                latest_ts = message_ts
        source_updated_at: datetime | None = None
        try:
            source_updated_at = datetime.fromtimestamp(float(latest_ts), tz=UTC)
        except (TypeError, ValueError):
            source_updated_at = None

        return NormalizedWorkEntity(
            entity_type="document",
            provider="slack",
            external_id=f"slack:{channel_id}:{thread_ts}",
            title=title,
            body_raw=body_raw,
            status=None,
            external_url=(
                f"https://app.slack.com/client/{workspace_id}/{channel_id}/p{str(thread_ts).replace('.', '')}"
            ),
            metadata_json={
                "channel_id": channel_id,
                "channel_name": channel_name,
                "thread_ts": thread_ts,
                "workspace_id": workspace_id,
                "reply_count": len(replies),
            },
            source_updated_at=source_updated_at or datetime.now(UTC),
        )
