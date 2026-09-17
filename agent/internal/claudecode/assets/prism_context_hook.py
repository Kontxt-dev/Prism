#!/usr/bin/env python3
"""Claude Code <-> Prism bridge hook: feeds indexed project context into
Claude Code sessions via SessionStart / UserPromptSubmit hooks.

This script only runs hooks — it has no setup of its own. Pairing, writing
this file to ~/.prism/hooks/, and wiring it into ~/.claude/settings.json are
all handled by Prism Agent (the desktop app): open it, go to the Claude Code
section, pair with a code from Prism's Connections page, then toggle Enable.

    python prism_context_hook.py            # reads hook JSON from stdin

No token configured, or Prism unreachable -> hook exits 0 with no output, so
Claude Code sessions in non-Prism projects (or before pairing) are unaffected.

Eval note: a `claude -p` one-shot call fires SessionStart and the first
UserPromptSubmit back to back for the same turn. Firing two broad-context
fetches for one turn is pure overhead, so UserPromptSubmit skips its own
fetch when it lands right after a SessionStart injection in the same
session (state/dedup below) — subsequent prompts in a resumed session still
get their own targeted fetch.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG_PATH = Path.home() / ".prism" / "claude-code-token.json"
STATE_DIR = Path.home() / ".prism" / "hook-state"
DEFAULT_API_BASE = "http://localhost:8000"
REQUEST_TIMEOUT_SECONDS = 300
MAX_CONTEXT_CHARS = 2500
RECENT_SESSION_START_WINDOW_SECONDS = 120

SESSION_START_QUERY = (
    "Give me a concise onboarding overview of this project: architecture, "
    "key modules, active work items, and anything important to know before "
    "making changes."
)
SESSION_START_SOURCES = {"startup", "resume", "clear"}
SESSION_START_LIMIT = 4
USER_PROMPT_LIMIT = 6
MAX_SYMBOLS_SHOWN = 5
MAX_SNIPPET_CHARS = 120


def load_config() -> dict | None:
    api_base = os.environ.get("PRISM_API_BASE")
    device_token = os.environ.get("PRISM_DEVICE_TOKEN")
    if device_token:
        return {"api_base": api_base or DEFAULT_API_BASE, "device_token": device_token}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if data.get("device_token"):
            return {"api_base": data.get("api_base") or DEFAULT_API_BASE, "device_token": data["device_token"]}
    return None


def api_request(api_base: str, path: str, *, method: str = "GET", body: dict | None = None, token: str | None = None) -> dict:
    url = f"{api_base.rstrip('/')}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _session_marker_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "unknown"
    return STATE_DIR / f"{safe}.session_start_at"


def mark_session_start(session_id: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _session_marker_path(session_id).write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass  # dedup is an optimization, never fatal


def consume_recent_session_start(session_id: str) -> bool:
    """True (and clears the marker) if SessionStart injected context for this
    session within the last RECENT_SESSION_START_WINDOW_SECONDS."""
    path = _session_marker_path(session_id)
    try:
        marked_at = float(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    try:
        path.unlink()
    except OSError:
        pass
    return (time.time() - marked_at) < RECENT_SESSION_START_WINDOW_SECONDS


def format_context(project_name: str, ctx: dict, *, include_memories: bool) -> str:
    lines = [f"# Prism project context: {project_name}"]

    symbols = ctx.get("symbols") or []
    if symbols:
        lines.append("\n## Relevant code")
        for s in symbols[:MAX_SYMBOLS_SHOWN]:
            path = s.get("file_path") or s.get("path") or "?"
            start = s.get("start_line")
            end = s.get("end_line")
            loc = f"{path}:{start}-{end}" if start else path
            snippet = (s.get("snippet") or s.get("content") or "").strip()
            lines.append(f"- {loc}" + (f" — {snippet[:MAX_SNIPPET_CHARS]}" if snippet else ""))

    work_items = ctx.get("work_items") or []
    if work_items:
        lines.append("\n## Active work")
        for w in work_items[:5]:
            key = w.get("key") or w.get("id") or "?"
            title = w.get("title") or w.get("summary") or ""
            status = w.get("status") or ""
            lines.append(f"- [{key}] {title} ({status})".strip())

    if include_memories:
        memories = ctx.get("memories") or []
        if memories:
            lines.append("\n## Prior context")
            for m in memories[:4]:
                text = m.get("fact_text") or m.get("response_summary") or ""
                if text:
                    lines.append(f"- {text[:200]}")

    text = "\n".join(lines)
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[:MAX_CONTEXT_CHARS] + "\n…(truncated)"
    return text


def run_hook() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0

    config = load_config()
    if not config:
        return 0  # not paired for this machine — stay silent

    event = payload.get("hook_event_name")
    session_id = payload.get("session_id") or ""
    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name

    if event == "SessionStart":
        if payload.get("source") not in SESSION_START_SOURCES:
            return 0
        query = SESSION_START_QUERY
        limit = SESSION_START_LIMIT
        include_memories = False
    elif event == "UserPromptSubmit":
        if session_id and consume_recent_session_start(session_id):
            # SessionStart just injected broad context for this same turn —
            # a second broad fetch back to back would be pure overhead.
            return 0
        query = (payload.get("prompt") or "").strip()
        if not query:
            return 0
        limit = USER_PROMPT_LIMIT
        include_memories = True
    else:
        return 0

    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/context",
            method="POST",
            body={
                "project_name": project_name,
                "query": query[:1000],
                "limit": limit,
            },
            token=config["device_token"],
        )
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return 0  # never block a Claude Code session on a Prism outage

    if event == "SessionStart" and session_id:
        mark_session_start(session_id)

    additional_context = format_context(project_name, result, include_memories=include_memories)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": event,
                    "additionalContext": additional_context,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(run_hook())
