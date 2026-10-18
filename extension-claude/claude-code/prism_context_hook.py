#!/usr/bin/env python3
"""Claude Code <-> Prism bridge hook: feeds indexed project context into
Claude Code sessions via SessionStart / UserPromptSubmit / PreCompact /
PostToolUse / Stop hooks.

This script only runs hooks — it has no setup of its own. Pairing, writing
this file to ~/.prism/hooks/, and wiring it into ~/.claude/settings.json are
all handled by Prism Agent (the desktop app): open it, go to the Claude Code
section, pair with a code from Prism's Connections page, then toggle Enable.

    python prism_context_hook.py            # reads hook JSON from stdin

No token configured, or Prism unreachable -> hook exits 0 with no output, so
Claude Code sessions in non-Prism projects (or before pairing) are unaffected.

What each event does:
- SessionStart: the ticket named by the git branch (feat/PAY-12-...), plus a
  one-line pointer to the prism MCP tools. No broad "onboarding" retrieval --
  a fixed query rarely lands on the code the session is about to touch.
  After compaction it also re-injects the snapshot PreCompact saved.
- UserPromptSubmit: tickets named in the prompt, plus a targeted retrieval
  on a short time budget. Follow-ups ("yes", "continue", slash commands) skip
  retrieval entirely -- the prompt text carries no query.
- PreCompact: saves what compaction tends to lose (ticket, files changed,
  recent requests) locally for re-injection and to Prism memory.
- PostToolUse(Read): relevance feedback for injected files.
- Stop: per-turn token usage, one count per API message.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG_PATH = Path.home() / ".prism" / "claude-code-token.json"
STATE_DIR = Path.home() / ".prism" / "hook-state"
KNOWN_PROJECTS_CACHE_PATH = STATE_DIR / "_known_projects.json"
MCP_SERVER_PATH = Path(__file__).resolve().with_name("prism_mcp.py")
DEFAULT_API_BASE = "http://localhost:8000"
REQUEST_TIMEOUT_SECONDS = 30
# UserPromptSubmit blocks the user's turn until it returns, so retrieval gets
# a hard budget: a cold /extension/context call measured ~24s, and waiting
# that long on every prompt costs more than the context saves. Over budget ->
# inject nothing (the backend cache still warms for the next identical query).
PROMPT_CONTEXT_TIMEOUT_SECONDS = 4
# Dedicated ES/Splunk fetch when /extension/context returns no log cards
# (common under the 4s budget). Kept under the UserPromptSubmit hook timeout.
PROMPT_LOGS_TIMEOUT_SECONDS = 3
# Ticket lookups run the ticket's own code-target retrieval server-side.
# SessionStart fires once, so it can afford longer than a prompt can.
SESSION_TICKET_TIMEOUT_SECONDS = 12
PROMPT_TICKET_TIMEOUT_SECONDS = 6
# Cut from 2500 -- every char here is a cache-write token paid on every
# fresh session, not just once. Trimmed after the owncast eval showed a
# ~5% token/cost premium per call for the injected pack.
MAX_CONTEXT_CHARS = 1200
# Runtime packs need a little more room so log cards aren't truncated away.
MAX_CONTEXT_CHARS_WITH_LOGS = 1600
MAX_TICKET_CHARS = 2500
MAX_COMPACT_SNAPSHOT_CHARS = 1500
# How long the known-projects list is trusted before re-fetching -- long
# enough that every hook call in a session doesn't hit /extension/projects,
# short enough that a project finishing its first index shows up without
# needing a fresh Claude Code session.
KNOWN_PROJECTS_TTL_SECONDS = 300
# Only these index_status values mean there's real structural/semantic data
# to retrieve -- "pending"/"failed"/"cancelled" (or a project Prism has
# never heard of at all) get skipped rather than firing a request that
# would come back empty anyway.
INDEXED_STATUSES = {"ready_structural", "indexing_semantic", "ready_semantic"}

SESSION_START_SOURCES = {"startup", "resume", "clear", "compact"}
# Requested from the API -- larger than what actually gets displayed
# (MAX_SYMBOLS_SHOWN) on purpose. filter_and_record_shown drops results
# whose file was already shown earlier this session; without a bigger raw
# pool to filter from, a session that's already covered a few files would
# just show fewer results instead of backfilling with fresh ones.
USER_PROMPT_LIMIT = 12
MAX_SYMBOLS_SHOWN = 3
MAX_SNIPPET_CHARS = 80
MAX_LOG_EVENTS_SHOWN = 3

# Fix 1: confidence gating. Below LOW, the match is noise -- injecting it
# just gets re-verified by hand, which is the exact overhead this hook
# exists to avoid. Between LOW and MID, give one pointer and nothing more.
CONFIDENCE_SKIP_BELOW = 0.35
CONFIDENCE_MINIMAL_BELOW = 0.6

# A prompt this short, or one of these acknowledgements, is a follow-up to
# the previous turn rather than a new question -- retrieval on its text finds
# nothing relevant and just adds latency.
MIN_QUERY_WORDS = 3
FOLLOW_UP_PROMPTS = {
    "yes", "y", "yep", "yeah", "no", "n", "ok", "okay", "k", "sure", "thanks",
    "thank you", "continue", "go on", "go ahead", "proceed", "do it", "go",
    "next", "done", "retry", "try again", "sounds good", "looks good", "lgtm",
}

# Jira-style keys. Uppercase-only in prompts so "utf-8" or "x-1" in prose
# don't fire lookups; branches are matched case-insensitively since
# feat/pay-12-retry is a common spelling.
TICKET_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")
BRANCH_TICKET_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,9}-\d{1,6})(?!\d)")
NOT_TICKET_PREFIXES = {"UTF", "ISO", "RFC", "SHA", "CVE", "HTTP", "TLS", "PEP", "GPT", "RELEASE", "HOTFIX", "V"}

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

# Natural-language cues that the ask is a runtime failure, not a code tour.
RUNTIME_FAILURE_RE = re.compile(
    r"(?i)\b("
    r"not\s+able|unable|can'?t|cannot|"
    r"fail(?:ed|ing|ure)?|error|exception|timeout|crash|5\d\d|"
    r"why\s+.+\s+(update|delete|fail|work|break)"
    r")\b"
)


def load_config() -> dict | None:
    # Kill switch for A/B runs (scripts/claude_code_ab.py): the baseline arm
    # gets the same machine, hooks file and MCP registration, with Prism inert.
    if os.environ.get("PRISM_CLAUDE_CODE_DISABLED") == "1":
        return None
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


def _ipv4_loopback(api_base: str) -> str:
    """localhost -> 127.0.0.1. Windows resolves localhost to ::1 first, and
    Docker Desktop's published ports don't answer there, so urllib waits out
    the whole timeout before trying IPv4 -- measured +4s on every prompt."""
    parts = urllib.parse.urlsplit(api_base)
    if parts.hostname != "localhost":
        return api_base
    netloc = "127.0.0.1" + (f":{parts.port}" if parts.port else "")
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def api_request(
    api_base: str,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    token: str | None = None,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> dict:
    url = f"{_ipv4_loopback(api_base).rstrip('/')}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8")) if raw else {}


REQUEST_ERRORS = (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError)


# --- Per-session state (dedup + already-shown files/tickets) ----------------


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


# --- Known-projects gate ----------------------------------------------------
#
# Machine-wide, not per-session: which projects the paired Prism account has
# actually indexed. The hook is wired into every Claude Code session on the
# machine (Enable() writes ~/.claude/settings.json, which is global), so
# without this it fires -- and reports token usage -- for every repo you
# open, indexed or not. This scopes it down to indexed projects only.


def _load_known_projects_cache() -> dict:
    try:
        return json.loads(KNOWN_PROJECTS_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_known_projects_cache(cache: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        KNOWN_PROJECTS_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")
    except OSError:
        pass  # cache is an optimization, never fatal


def _fetch_known_projects(config: dict) -> dict[str, str] | None:
    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/projects",
            method="GET",
            token=config["device_token"],
            timeout=10,
        )
    except REQUEST_ERRORS:
        return None
    projects = result if isinstance(result, list) else []
    return {p["name"]: p.get("index_status", "") for p in projects if p.get("name")}


def is_project_indexed(project_name: str, config: dict) -> bool:
    """True only for a project Prism has actually indexed (or is at least
    partway through indexing structurally) -- never fires the context or
    usage hooks for a repo Prism has never heard of. Fails closed: if the
    projects list can't be fetched at all (Prism unreachable, cache empty),
    treat the project as not indexed rather than guessing."""
    cache = _load_known_projects_cache()
    fetched_at = cache.get("fetched_at", 0)
    projects = cache.get("projects")
    if projects is None or (time.time() - fetched_at) >= KNOWN_PROJECTS_TTL_SECONDS:
        fresh = _fetch_known_projects(config)
        if fresh is not None:
            projects = fresh
            _save_known_projects_cache({"fetched_at": time.time(), "projects": projects})
        elif projects is None:
            return False  # never fetched successfully -- fail closed

    return projects.get(project_name, "") in INDEXED_STATUSES


# --- Tickets ------------------------------------------------------------------


def _is_ticket_key(key: str) -> bool:
    return key.split("-", 1)[0] not in NOT_TICKET_PREFIXES


def ticket_keys_in_prompt(prompt: str) -> list[str]:
    return list(dict.fromkeys(k for k in TICKET_KEY_RE.findall(prompt or "") if _is_ticket_key(k)))


def current_branch(cwd: str) -> str | None:
    """Branch name from .git/HEAD without spawning git (hooks run on every
    prompt; a subprocess per call adds up). Handles worktrees, where .git is
    a file pointing at the real git dir."""
    here = Path(cwd).resolve()
    for d in (here, *here.parents):
        dot_git = d / ".git"
        try:
            if dot_git.is_file():
                line = dot_git.read_text(encoding="utf-8").strip()
                if not line.startswith("gitdir:"):
                    return None
                git_dir = Path(line.split(":", 1)[1].strip())
                head = (git_dir if git_dir.is_absolute() else d / git_dir) / "HEAD"
            elif dot_git.is_dir():
                head = dot_git / "HEAD"
            else:
                continue
            ref = head.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return ref[len("ref: refs/heads/"):] if ref.startswith("ref: refs/heads/") else None
    return None


def ticket_key_from_branch(branch: str | None) -> str | None:
    for match in BRANCH_TICKET_KEY_RE.findall(branch or ""):
        key = match.upper()
        if _is_ticket_key(key):
            return key
    return None


def fetch_ticket(config: dict, project_name: str, key: str, timeout: float) -> str | None:
    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/work/ticket",
            method="POST",
            body={"project_name": project_name, "work_key": key},
            token=config["device_token"],
            timeout=timeout,
        )
    except REQUEST_ERRORS:
        return None  # not synced, no access, or slow -- never block on it
    text = (result.get("text") or "").strip()
    return text[:MAX_TICKET_CHARS] if text else None


def _unseen_tickets(session_id: str, keys: list[str]) -> list[str]:
    seen = set(load_state(session_id).get("tickets") or []) if session_id else set()
    return [k for k in keys if k not in seen]


def _record_tickets(session_id: str, keys: list[str]) -> None:
    if not session_id or not keys:
        return
    state = load_state(session_id)
    state["tickets"] = list(dict.fromkeys((state.get("tickets") or []) + keys))
    save_state(session_id, state)


# --- Formatting -------------------------------------------------------------


def tools_note(project_name: str, root: str) -> str | None:
    """One line telling the model the prism MCP tools exist. Factual framing,
    not an instruction -- imperative injected text ("you must use X") reads
    as a prompt-injection attempt and gets flagged instead of followed."""
    if not MCP_SERVER_PATH.exists():
        return None
    return (
        f"Prism has indexed {project_name}. Its MCP tools replace grep-then-read: "
        "mcp__prism__search to locate code for a question (one call, then use the spans it returns), "
        "mcp__prism__symbol for one function's body (instead of reading its file), "
        "mcp__prism__references for callers and covering tests (instead of grepping for the name), "
        "mcp__prism__outline for a large file's layout, then Read only that line range. "
        "mcp__prism__ticket loads a ticket. "
        "mcp__prism__logs fetches live Elasticsearch/Splunk errors for runtime failures "
        "('not able to X', 5xx, timeouts) — prefer it before Shell/DB probes when the ask is "
        "why something failed; injected RUNTIME EVIDENCE is the same source. "
        "For diagnosis-only why-questions, opening the implicated file is enough — "
        "copying the app, starting a local server, or probing the DB to re-trigger the error "
        "usually burns tokens without changing the answer. "
        "Grep/Read are the fallback when a tool returns nothing. "
        # Prism paths are repo-relative and Read needs an absolute path; without
        # the root the model guessed one and half the reads failed (owncast A/B v2).
        f"Paths Prism returns are relative to {root}."
    )


def _format_log_events(events: list[dict], *, limit: int = MAX_LOG_EVENTS_SHOWN) -> list[str]:
    """Compact RUNTIME EVIDENCE lines for the prompt hook (stdlib only)."""
    if not events:
        return []
    lines = [
        "## RUNTIME EVIDENCE (application logs)",
        "Live/memory cards below name the failure; lead with that cause, then open "
        "only the file/path they point at. Prefer live over memory/stale_cache. "
        "Do not catalog every code branch as equal alternatives, and do not claim "
        "logs are missing while this section is present.",
    ]
    for i, ev in enumerate(events[:limit], start=1):
        if not isinstance(ev, dict):
            continue
        src = ev.get("source") or "live"
        provider = ev.get("provider") or "logs"
        level = ev.get("level") or "?"
        service = ev.get("service") or "?"
        title = str(ev.get("title") or "event").replace("\n", " ")[:120]
        lines.append(f"{i}. [{provider}/{src}] {level} {service} — {title}")
        bits = []
        if ev.get("status_code"):
            bits.append(f"status={ev['status_code']}")
        if ev.get("route"):
            bits.append(f"route={ev['route']}")
        if ev.get("exception_type"):
            bits.append(f"exc={ev['exception_type']}")
        if bits:
            lines.append(f"   {' '.join(bits)}")
        if ev.get("top_file"):
            lines.append(f"   file: {ev['top_file']}")
        if ev.get("message"):
            lines.append(f"   msg: {str(ev['message']).replace(chr(10), ' ')[:160]}")
    return lines


def format_context(project_name: str, ctx: dict, symbols: list[dict], *, include_memories: bool) -> str:
    lines = [f"# Prism project context: {project_name}"]

    # Logs first: runtime asks must not bury evidence under a code tour.
    log_lines = _format_log_events(ctx.get("log_events") or [])
    if log_lines:
        lines.append("")
        lines.extend(log_lines)

    if symbols:
        # Factual framing, not an instruction (see tools_note).
        lines.append(
            "\nCode excerpts below are pulled just now from this repository's "
            "current on-disk state, exact file:line spans."
        )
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

    limit = MAX_CONTEXT_CHARS_WITH_LOGS if log_lines else MAX_CONTEXT_CHARS
    return _cut_on_line("\n".join(lines), limit)


def wants_runtime_logs(prompt: str) -> bool:
    return bool(RUNTIME_FAILURE_RE.search(prompt or ""))


def runtime_diag_note() -> str:
    """Factual note (not an imperative) so diagnosis asks skip local reproduction."""
    return (
        "Prism runtime diagnosis: for why / not-able failure questions, "
        "mcp__prism__logs and any RUNTIME EVIDENCE section are the primary evidence. "
        "Opening the implicated file (or mcp__prism__symbol) is enough to explain the crash. "
        "Standing up a local server, copying the project, or probing the DB to re-trigger "
        "the error is usually unnecessary for a diagnosis-only ask."
    )


def fetch_log_events(
    config: dict, project_name: str, prompt: str, *, timeout: float = PROMPT_LOGS_TIMEOUT_SECONDS
) -> list[dict]:
    """Live ES/Splunk cards via the dedicated extension endpoint."""
    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/work/logs",
            method="POST",
            body={
                "project_name": project_name,
                "query": (prompt or "")[:1000],
                "limit": MAX_LOG_EVENTS_SHOWN,
            },
            token=config["device_token"],
            timeout=timeout,
        )
    except REQUEST_ERRORS:
        return []
    return [e for e in (result.get("log_events") or []) if isinstance(e, dict)]


def _cut_on_line(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit("\n", 1)[0] + "\n…(truncated)"


def emit(event: str, parts: list[str | None]) -> int:
    text = "\n\n".join(p for p in parts if p)
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))
    return 0


# --- Hook events --------------------------------------------------------


def handle_session_start(payload: dict, config: dict) -> int:
    source = payload.get("source")
    if source not in SESSION_START_SOURCES:
        return 0
    session_id = payload.get("session_id") or ""
    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name
    if not is_project_indexed(project_name, config):
        return 0

    parts: list[str | None] = [tools_note(project_name, str(Path(cwd).resolve()))]
    if source == "compact" and session_id:
        parts.append(load_state(session_id).get("compact_snapshot"))

    branch = current_branch(cwd)
    key = ticket_key_from_branch(branch)
    if key:
        ticket = fetch_ticket(config, project_name, key, SESSION_TICKET_TIMEOUT_SECONDS)
        if ticket:
            parts.append(f"## Ticket for branch {branch}\n{ticket}")
            _record_tickets(session_id, [key])
    return emit("SessionStart", parts)


def is_follow_up(prompt: str) -> bool:
    text = prompt.strip().lower().rstrip("!.?")
    if not text or text.startswith("/"):
        return True
    return text in FOLLOW_UP_PROMPTS or len(text.split()) < MIN_QUERY_WORDS


def handle_user_prompt(payload: dict, config: dict) -> int:
    session_id = payload.get("session_id") or ""
    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name
    prompt = (payload.get("prompt") or "").strip()

    keys = _unseen_tickets(session_id, ticket_keys_in_prompt(prompt))
    if (not keys and is_follow_up(prompt)) or not is_project_indexed(project_name, config):
        return 0

    parts: list[str | None] = []
    for key in keys[:2]:
        ticket = fetch_ticket(config, project_name, key, PROMPT_TICKET_TIMEOUT_SECONDS)
        if ticket:
            parts.append(ticket)
            _record_tickets(session_id, [key])

    if not is_follow_up(prompt):
        if wants_runtime_logs(prompt):
            # Outside the truncated context pack so it survives MAX_CONTEXT_CHARS.
            parts.append(runtime_diag_note())
        parts.append(fetch_prompt_context(config, session_id, project_name, prompt))
    return emit("UserPromptSubmit", parts)


def fetch_prompt_context(config: dict, session_id: str, project_name: str, prompt: str) -> str | None:
    result: dict | None
    try:
        result = api_request(
            config["api_base"],
            "/api/v1/extension/context",
            method="POST",
            body={"project_name": project_name, "query": prompt[:1000], "limit": USER_PROMPT_LIMIT},
            token=config["device_token"],
            timeout=PROMPT_CONTEXT_TIMEOUT_SECONDS,
        )
    except REQUEST_ERRORS:
        result = None  # over budget or Prism down -- may still fetch logs below

    log_events: list[dict] = []
    symbols: list[dict] = []
    include_memories = True
    work_items: list = []
    memories: list = []
    confidence = 0.0

    if result is not None:
        # Fix 1: confidence gate -- a weak code match is noise, but live/memory
        # log cards still belong in the turn (runtime asks often score low on code).
        confidence = float(result.get("confidence") or 0.0)
        log_events = [e for e in (result.get("log_events") or []) if isinstance(e, dict)]
        symbols = list(result.get("symbols") or [])
        work_items = list(result.get("work_items") or [])
        memories = list(result.get("memories") or [])
        if confidence < CONFIDENCE_SKIP_BELOW and not log_events:
            if not wants_runtime_logs(prompt):
                return None
            # Runtime ask: drop weak code; dedicated logs fetch may still save the turn.
            symbols, work_items, memories = [], [], []
            include_memories = False
        elif confidence < CONFIDENCE_MINIMAL_BELOW and not log_events:
            symbols = symbols[:1]
            include_memories = False
        elif confidence < CONFIDENCE_MINIMAL_BELOW:
            # Keep code thin when confidence is low; logs already carry the ask.
            symbols = symbols[:1]

    # Context often times out before EventResolver finishes; pull logs directly.
    if wants_runtime_logs(prompt) and not log_events:
        log_events = fetch_log_events(config, project_name, prompt)

    if result is None and not log_events:
        return None

    # Fix 3: don't re-show a file already surfaced earlier this session.
    if result is not None and session_id and symbols:
        symbols = filter_and_record_shown(session_id, symbols)
        record_prism_session_id(session_id, result.get("session_id"))
    elif result is not None and session_id:
        record_prism_session_id(session_id, result.get("session_id"))
    if not symbols and not log_events and not (
        work_items or (include_memories and memories)
    ):
        return None  # nothing new to say

    ctx = {
        "log_events": log_events,
        "work_items": work_items,
        "memories": memories if include_memories else [],
    }
    return format_context(project_name, ctx, symbols, include_memories=include_memories)


# --- PreCompact ---------------------------------------------------------------


def _iter_transcript(transcript_path: str):
    try:
        with open(transcript_path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict):
                    yield entry
    except OSError:
        return


def _user_text(entry: dict) -> str | None:
    """A real typed prompt -- not a tool result, not injected meta text."""
    if entry.get("type") != "user" or entry.get("isMeta"):
        return None
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        content = " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(content, str):
        return None
    text = content.strip()
    return text if text and not text.startswith("<") else None


def build_compact_snapshot(transcript_path: str, cwd: str, tickets: list[str]) -> str | None:
    """What compaction's summary tends to drop: the exact files touched and
    the user's own words. Kept small -- it's re-injected on every
    post-compaction SessionStart."""
    files: list[str] = []
    requests: list[str] = []
    root = Path(cwd).resolve()
    for entry in _iter_transcript(transcript_path):
        text = _user_text(entry)
        if text:
            requests.append(text)
            continue
        if entry.get("type") != "assistant":
            continue
        for block in (entry.get("message") or {}).get("content") or []:
            if not (isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in EDIT_TOOLS):
                continue
            raw = (block.get("input") or {}).get("file_path") or (block.get("input") or {}).get("notebook_path")
            if raw:
                path = Path(raw)
                try:
                    raw = str(path.resolve().relative_to(root))
                except ValueError:
                    pass
                files.append(raw)

    files = list(dict.fromkeys(files))
    if not (files or requests or tickets):
        return None
    lines = ["## Session state saved before compaction"]
    if tickets:
        lines.append("Tickets: " + ", ".join(tickets))
    if files:
        lines.append("Files changed this session:")
        lines += [f"- {f}" for f in files[-15:]]
    if requests:
        lines.append("Most recent user requests (oldest first):")
        lines += [f"- {r[:240]}" for r in requests[-3:]]
    return _cut_on_line("\n".join(lines), MAX_COMPACT_SNAPSHOT_CHARS)


def handle_pre_compact(payload: dict, config: dict) -> int:
    session_id = payload.get("session_id") or ""
    transcript_path = payload.get("transcript_path")
    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name
    if not session_id or not transcript_path or not is_project_indexed(project_name, config):
        return 0

    state = load_state(session_id)
    snapshot = build_compact_snapshot(transcript_path, cwd, state.get("tickets") or [])
    if not snapshot:
        return 0
    state["compact_snapshot"] = snapshot
    save_state(session_id, state)

    try:
        api_request(
            config["api_base"],
            "/api/v1/extension/remember",
            method="POST",
            body={"project_name": project_name, "text": snapshot[:2000]},
            token=config["device_token"],
            timeout=5,
        )
    except REQUEST_ERRORS:
        pass  # the local copy is what re-injection uses; memory is a bonus
    return 0


# --- PostToolUse / Stop --------------------------------------------------------


def handle_post_tool_use(payload: dict, config: dict) -> int:
    """Report back to Prism when Claude opens a file that this session's
    context injection actually surfaced. Pure signal capture -- not yet
    consumed by ranking, see record_context_feedback in the backend."""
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
        api_request(
            config["api_base"],
            f"/api/v1/extension/sessions/{prism_session_id}/feedback",
            method="POST",
            body={"file_path": file_path},
            token=config["device_token"],
            timeout=10,
        )
    except REQUEST_ERRORS:
        pass  # best-effort signal, never worth surfacing an error for
    return 0


def handle_stop(payload: dict, config: dict) -> int:
    """Sum the tokens Claude Code burned this turn by diffing the transcript
    file since the last line this hook processed, and report them to Prism --
    tokens + model only, no cost.

    Claude Code writes one transcript line per content block (text, each
    tool_use), and every line of the same API message repeats that message's
    full usage. Summing lines overcounts ~2x on tool-heavy turns, so each
    message.id is counted once. Lines without an id are counted individually."""
    session_id = payload.get("session_id") or ""
    transcript_path = payload.get("transcript_path")
    if not session_id or not transcript_path:
        return 0

    cwd = payload.get("cwd") or os.getcwd()
    project_name = Path(cwd).name
    if not is_project_indexed(project_name, config):
        return 0

    state = load_state(session_id)
    offset = int(state.get("transcript_lines_read") or 0)

    try:
        with open(transcript_path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return 0

    if offset > len(lines):
        offset = 0  # transcript rotated/cleared under us -- start over
        state.pop("last_message_id", None)
    new_lines = lines[offset:]
    if not new_lines:
        return 0

    input_tokens = cache_creation_tokens = cache_read_tokens = output_tokens = 0
    model = ""
    message_count = 0
    # Seeded with the previous turn's last id in case one message's lines
    # straddle two Stop calls.
    seen_ids = {state["last_message_id"]} if state.get("last_message_id") else set()
    for line in new_lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = entry.get("message") if isinstance(entry, dict) else None
        if not isinstance(message, dict):
            continue
        usage = message.get("usage")
        if entry.get("type") != "assistant" or not isinstance(usage, dict):
            continue
        message_id = message.get("id")
        if message_id:
            if message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            state["last_message_id"] = message_id
        input_tokens += int(usage.get("input_tokens") or 0)
        cache_creation_tokens += int(usage.get("cache_creation_input_tokens") or 0)
        cache_read_tokens += int(usage.get("cache_read_input_tokens") or 0)
        output_tokens += int(usage.get("output_tokens") or 0)
        message_count += 1
        if message.get("model"):
            model = message["model"]

    state["transcript_lines_read"] = len(lines)
    save_state(session_id, state)

    if message_count == 0:
        return 0

    try:
        api_request(
            config["api_base"],
            "/api/v1/extension/claude-code/usage",
            method="POST",
            body={
                "claude_session_id": session_id,
                "project_name": project_name,
                "model": model or "unknown",
                "input_tokens": input_tokens,
                "cache_creation_tokens": cache_creation_tokens,
                "cache_read_tokens": cache_read_tokens,
                "output_tokens": output_tokens,
                "message_count": message_count,
            },
            token=config["device_token"],
            timeout=15,
        )
    except REQUEST_ERRORS:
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

    handlers = {
        "SessionStart": handle_session_start,
        "UserPromptSubmit": handle_user_prompt,
        "PreCompact": handle_pre_compact,
        "PostToolUse": handle_post_tool_use,
        "Stop": handle_stop,
    }
    handler = handlers.get(payload.get("hook_event_name"))
    return handler(payload, config) if handler else 0


if __name__ == "__main__":
    sys.exit(run_hook())
