#!/usr/bin/env python3
"""Claude Code <-> Prism bridge hook: feeds indexed project context into
Claude Code sessions via SessionStart / UserPromptSubmit / PostToolUse hooks.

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
# Requested from the API -- larger than what actually gets displayed
# (MAX_SYMBOLS_SHOWN) on purpose. filter_and_record_shown drops results
# whose file was already shown earlier this session; without a bigger raw
# pool to filter from, a session that's already covered a few files would
# just show fewer results instead of backfilling with fresh ones. Doesn't
# cost Claude Code anything extra -- MAX_SYMBOLS_SHOWN still caps what's
# printed, this only changes how much Prism computes server-side.
SESSION_START_LIMIT = 8
USER_PROMPT_LIMIT = 12
MAX_SYMBOLS_SHOWN = 5
MAX_SNIPPET_CHARS = 120

# Fix 1: confidence gating. Below LOW, the match is noise -- injecting it
# just gets re-verified by hand, which is the exact overhead this hook
# exists to avoid. Between LOW and MID, give one pointer and nothing more.
CONFIDENCE_SKIP_BELOW = 0.35
CONFIDENCE_MINIMAL_BELOW = 0.6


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


def api_request(
    api_base: str,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    token: str | None = None,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> dict:
    url = f"{api_base.rstrip('/')}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8")) if raw else {}


# --- Fix 3: per-session state (dedup + already-shown files) ---------------


def _state_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "unknown"
    return STATE_DIR / f"{safe}.json"


def load_state(session_id: str) -> dict:
    try:
        return json.loads(_state_path(session_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(session_id: str, state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _state_path(session_id).write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass  # state is an optimization, never fatal


def should_skip_first_prompt_fetch(session_id: str) -> bool:
    """True (and marks it consumed) exactly once per session: when a
    UserPromptSubmit lands within RECENT_SESSION_START_WINDOW_SECONDS of
    SessionStart's own fetch for the same session -- avoids paying for two
    broad fetches on the same turn. Only fires once; later prompts in a
    long session always get their own fetch."""
    state = load_state(session_id)
    if state.get("first_prompt_consumed"):
        return False
    started_at = state.get("session_start_at")
    if started_at is None:
        return False
    state["first_prompt_consumed"] = True
    save_state(session_id, state)
    return (time.time() - started_at) < RECENT_SESSION_START_WINDOW_SECONDS


def mark_session_started(session_id: str) -> None:
    # Only sets the timestamp used by should_skip_first_prompt_fetch --
    # shown_files itself is maintained by filter_and_record_shown, called
    # separately for every event including this one.
    state = load_state(session_id)
    state["session_start_at"] = time.time()
    save_state(session_id, state)


def _symbol_key(s: dict) -> str | None:
    path = s.get("file_path")
    if not path:
        return None
    span = s.get("lines")
    return f"{path}::{span}" if span else path


def filter_and_record_shown(session_id: str, symbols: list[dict]) -> list[dict]:
    """Drops symbols already shown (same file *and* line span) earlier in
    this session, then records the new ones -- a long session stops
    re-injecting the exact same snippet turn after turn, without silencing
    other symbols that happen to live in the same file."""
    state = load_state(session_id)
    shown_keys = set(state.get("shown_symbols") or [])
    shown_files = set(state.get("shown_files") or [])
    fresh = [s for s in symbols if _symbol_key(s) not in shown_keys]

    new_keys = [k for k in (_symbol_key(s) for s in fresh) if k]
    new_files = [p for p in (s.get("file_path") for s in fresh) if p]
    if new_keys or new_files:
        state["shown_symbols"] = list(dict.fromkeys(list(shown_keys) + new_keys))
        state["shown_files"] = list(dict.fromkeys(list(shown_files) + new_files))
        save_state(session_id, state)
    return fresh


def record_prism_session_id(claude_session_id: str, prism_session_id: str | None) -> None:
    if not prism_session_id:
        return
    state = load_state(claude_session_id)
    state["prism_session_id"] = prism_session_id
    save_state(claude_session_id, state)


# --- Formatting -------------------------------------------------------------


def format_context(project_name: str, ctx: dict, symbols: list[dict], *, include_memories: bool) -> str:
    lines = [f"# Prism project context: {project_name}"]
    if symbols:
        # Factual framing, not an instruction -- imperative-sounding injected
        # text ("you must trust this") tends to read as a prompt-injection
        # attempt and gets flagged back to the user instead of used. Stating
        # it as a fact about where the excerpts came from gets the same
        # effect (less redundant re-reading of files already shown here)
        # without tripping that.
        lines.append(
            "Code excerpts below are pulled just now from this repository's "
            "current on-disk state, exact file:line spans."
        )

    if symbols:
        lines.append("\n## Relevant code")
        for s in symbols[:MAX_SYMBOLS_SHOWN]:
            path = s.get("file_path") or "?"
            span = s.get("lines")  # e.g. "49-586", already a formatted string
            loc = f"{path}:{span}" if span else path
            name = s.get("qualified_name")
            code = (s.get("code") or "").strip()
            head = f"- {loc}" + (f" `{name}`" if name else "")
            lines.append(head + (f" — {code[:MAX_SNIPPET_CHARS]}" if code else ""))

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


# --- Hook events --------------------------------------------------------


def handle_context_hook(event: str, payload: dict, config: dict) -> int:
    session_id = payload.get("session_id") or ""
    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name

    if event == "SessionStart":
        if payload.get("source") not in SESSION_START_SOURCES:
            return 0
        query = SESSION_START_QUERY
        limit = SESSION_START_LIMIT
        include_memories = False
    else:  # UserPromptSubmit
        if session_id and should_skip_first_prompt_fetch(session_id):
            return 0
        query = (payload.get("prompt") or "").strip()
        if not query:
            return 0
        limit = USER_PROMPT_LIMIT
        include_memories = True

    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/context",
            method="POST",
            body={"project_name": project_name, "query": query[:1000], "limit": limit},
            token=config["device_token"],
        )
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return 0  # never block a Claude Code session on a Prism outage

    # Fix 1: confidence gate -- a weak match is closer to noise than signal.
    confidence = float(result.get("confidence") or 0.0)
    if confidence < CONFIDENCE_SKIP_BELOW:
        if event == "SessionStart" and session_id:
            mark_session_started(session_id)
        return 0
    symbols = result.get("symbols") or []
    if confidence < CONFIDENCE_MINIMAL_BELOW:
        symbols = symbols[:1]
        include_memories = False

    # Fix 3: don't re-show a file already surfaced earlier this session.
    if session_id:
        symbols = filter_and_record_shown(session_id, symbols)
    if not symbols and not (result.get("work_items") or (include_memories and result.get("memories"))):
        if event == "SessionStart" and session_id:
            mark_session_started(session_id)
        return 0  # nothing new to say

    if session_id:
        if event == "SessionStart":
            mark_session_started(session_id)
        record_prism_session_id(session_id, result.get("session_id"))

    additional_context = format_context(project_name, result, symbols, include_memories=include_memories)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": additional_context}}))
    return 0


def handle_post_tool_use(payload: dict, config: dict) -> int:
    """Fix 2 (capture half): report back to Prism when Claude opens a file
    that this session's context injection actually surfaced. Pure signal
    capture -- not yet consumed by ranking, see record_context_feedback in
    the backend for the current scope of this."""
    if payload.get("tool_name") != "Read":
        return 0
    session_id = payload.get("session_id") or ""
    if not session_id:
        return 0
    file_path = (payload.get("tool_input") or {}).get("file_path")
    if not file_path:
        return 0

    state = load_state(session_id)
    prism_session_id = state.get("prism_session_id")
    shown = state.get("shown_files") or []
    if not prism_session_id or not any(file_path.endswith(p) or p.endswith(file_path) for p in shown):
        return 0  # only report opens that match something we actually injected

    try:
        # PostToolUse's own external hook timeout is set short (15s, see
        # claudecode.go) since it blocks progress after every Read -- match
        # that here so we fail fast on our side rather than being killed
        # externally with everything discarded.
        api_request(
            config["api_base"],
            f"/api/v1/extension/sessions/{prism_session_id}/feedback",
            method="POST",
            body={"file_path": file_path},
            token=config["device_token"],
            timeout=10,
        )
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        pass  # best-effort signal, never worth surfacing an error for
    return 0


def run_hook() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0

    config = load_config()
    if not config:
        return 0  # not paired for this machine — stay silent

    event = payload.get("hook_event_name")
    if event in ("SessionStart", "UserPromptSubmit"):
        return handle_context_hook(event, payload, config)
    if event == "PostToolUse":
        return handle_post_tool_use(payload, config)
    return 0


if __name__ == "__main__":
    sys.exit(run_hook())
