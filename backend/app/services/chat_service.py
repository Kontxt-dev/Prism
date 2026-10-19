from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from app.config import settings
from app.context.assembler import ContextAssembler
from app.context.live_fs import (
    is_live_available,
    live_grep_files,
    live_list_files,
    live_read_file,
)
from app.context.pin_parser import extract_pins
from app.context.prompt_block import format_context_block
from app.core.exceptions import AnchorAmbiguousError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models.chat_conversation import ChatConversation
from app.db.models.chat_message import ChatMessage
from app.infrastructure.llm_gateway import get_llm_gateway
from app.intelligence.file_listing import listing_summary
from app.intelligence.file_reader import read_evidence_symbols, read_summary
from app.intelligence.generation_quality import looks_truncated
from app.intelligence.grep_search import grep_summary
from app.intelligence.query_parser import parse_query_constraints
from app.intelligence.task_kind import (
    CHANGE_EXISTING,
    DEBUG,
    EXPLAIN,
    IMPLEMENT_NEW,
    classify_task_kind,
    content_span_count,
    looks_like_stack_setup,
    prefer_scaffold_for_kind,
    refine_task_kind,
    should_skip_verification,
)
from app.observability.usage_context import (
    OP_CHAT_CANVAS,
    OP_CHAT_TITLE,
    set_usage_context,
    usage_scope,
)
from app.repositories.chat_repository import (
    ChatConversationRepository,
    ChatMessageRepository,
)
from app.repositories.project_repository import ProjectRepository
from app.services.agent_rpc_client import (
    AgentOfflineError,
    AgentRpcError,
    AgentRpcTimeoutError,
)
from app.services.chat_grounding import (
    attach_ledger,
    compact_ledger_message,
    make_grep_cache_key,
    make_listing_cache_key,
    make_read_cache_key,
    pinned_work_key_from_conversation,
)
from app.services.work_formatter import format_work_search_results, format_work_snapshot

logger = get_logger(__name__)

_TITLE_MAX = 80
_CHAT_CONTEXT_BLOCK_MAX_CHARS = 9000
_CHAT_HISTORY_MAX_MESSAGES = 20
_CHAT_HISTORY_MAX_CHARS = 24000
_MAX_TOOL_ROUNDS = 15
_MAX_CANVAS_HISTORY = 20
# Keep chat evidence density aligned with MCP/assembler defaults (not a thin top-6).
_TOOL_SEARCH_LIMIT = 12


def _parse_symbol_lines(lines: Any) -> tuple[int, int]:
    """Parse assembler compact 'start-end' line strings into ints."""
    if isinstance(lines, (list, tuple)) and len(lines) >= 2:
        try:
            return int(lines[0]), int(lines[1])
        except (TypeError, ValueError):
            return 1, 1
    text = str(lines or "").strip()
    if "-" in text:
        left, _, right = text.partition("-")
        try:
            return int(left), int(right or left)
        except ValueError:
            return 1, 1
    try:
        n = int(text)
        return n, n
    except ValueError:
        return 1, 1

_FORCE_ANSWER_GROUNDED_PROMPT = (
    "Write your reply to the user's latest message now. "
    "Rules: (1) Do not call tools. "
    "(2) Never output tool_call / function XML or JSON. "
    "(3) Cite only files present in the tool evidence above, using `path:start-end` and a "
    "short verbatim quote from the retrieved span. "
    "(4) If code evidence is missing, weak, or only demos, say that clearly — "
    "do not invent implementations or file associations. "
    "(5) Respect any user exclusions (e.g. do not use demos). "
    "(6) Every definitive behavioral claim (what code does, does not do, blocks, races, "
    "buffers, guarantees) must be traceable to read_file content or search spans you actually "
    "saw — not to how similar frameworks typically behave. A vague evidence disclaimer "
    "earlier in your answer does not license a confident claim later in it: if you did not "
    "see the specific implementing code for a claim, mark that claim itself as inferred or "
    "unverified at the point you make it, rather than stating it as fact. "
    "Do not say a contract, key, or refresh path is missing or 'likely' unless you searched "
    "or read it; if a relative import of a file you read was not opened, say that hop is unread. "
    "(7) Complete the full answer — do not stop mid-sentence or mid-list. "
    "(8) If the request was genuinely ambiguous and you decided to ask the user a clarifying "
    "question instead of answering, ask it — do not guess just to fill the turn. "
    "(9) Where it helps, close with one or two specific follow-ups you could investigate next, "
    "grounded in what you actually saw."
)

_FORCE_ANSWER_ABSTAIN_PROMPT = (
    "Write your reply now. Indexed retrieval did not return implementing file contents "
    "for this question. Do NOT invent pipelines, file paths, APIs, or code behavior. "
    "Say that Prism could not ground an answer in retrieved code and what the user can "
    "retry (a path, symbol, or ticket key). Do not claim investigation is finished."
)

_FORCE_ANSWER_IMPLEMENT_NEW_PROMPT = (
    "Write a scaffold answer for adding something that may not exist in this repo yet. "
    "Rules: (1) Do not call tools. (2) Never output tool_call XML/JSON. "
    "(3) Label analog code as analog — do not claim the requested feature already exists. "
    "(4) Proposed new files must sit next to a listed analog directory from the evidence. "
    "(5) Unknown product decisions → questions, not invented APIs. "
    "(6) Cite analog, registration seam, and manifest spans from the tool evidence as "
    "`path:start-end` with a short verbatim quote. Listings and outlines are not citable."
)

_FORCE_ANSWER_IMPLEMENT_NEW_EMPTY_PROMPT = (
    "Search failed or returned no usable analog/seam evidence. Write only a short Task "
    "restating the request and Open Questions. Do not invent existing APIs, modules, or "
    "file paths. Do not claim investigation finished."
)

# Default used by generate_final_answer when the caller does not pick a contract.
_FORCE_ANSWER_PROMPT = _FORCE_ANSWER_GROUNDED_PROMPT

_CONTINUE_ANSWER_PROMPT = (
    "Continue from the last complete sentence. Do not restart. "
    "Finish the remaining steps with citations from the tool evidence."
)

_CANVAS_INVESTIGATE_PROMPT = (
    "A first evidence pack is already in this thread. "
    "Continue calling tools until you can cite the specific functions or classes "
    "that implement the requested behavior in their actual code bodies — not just "
    "their imports, re-exports, or route registrations. A file that only imports "
    "or routes to the implementation is not sufficient evidence. "
    "Only stop calling tools and write the composed prompt when you have "
    "retrieved at least one code body (function, class, or method definition) "
    "that directly performs the described behavior.\n\n"
    "If the request describes a bug: finding code that looks related is not the same as "
    "proving it causes the symptom. Before concluding, try to actually trace the mechanism — "
    "does this code run on the path that produces the symptom, and does its actual behavior "
    "(not just its presence near other relevant-looking code) explain it? If two rounds of "
    "investigation still leave that link unproven, stop trying to force a confident cause and "
    "plan to surface it as an open question instead.\n\n"
    "If a fetched ticket's status is Done/Resolved/Closed but the request still asks you to "
    "'fix' it: that is a contradiction, not evidence of a live defect. One search to confirm "
    "the implementation it describes actually exists is enough. Do not keep searching for "
    "'why it doesn't work' without a concrete symptom to chase — an error message, a log line, "
    "reproduction steps. Static code alone rarely proves something that already shipped is "
    "still broken. Report what you found, and put the Done-vs-fix discrepancy itself in Open "
    "Questions rather than continuing to search for a bug the evidence gives no reason to "
    "believe exists.\n\n"
    "Library or prebuilt-option claims require a retrieved manifest span."
)

_CANVAS_REPAIR_PROMPT = (
    "The composed prompt failed verification:\n{violations}\n"
    "Rewrite the full prompt and fix every violation. Do not claim the feature already "
    "exists. Do not invent paths. Output only the prompt."
)

_CANVAS_IMPLEMENT_NEW_ADDENDUM = (
    "NEW-FEATURE CONTRACT (this request is additive; the feature may be absent):\n"
    "- Omit ## Root Cause entirely.\n"
    "- ## Context = labeled analog / convention / manifest from retrieved evidence, not a "
    "claim that the feature already exists.\n"
    "- ## Files Likely Touched: split into Existing to extend vs New to create (proposed; "
    "parent listed or analog dir).\n"
    "- ## Prebuilt Options Considered only if a dependency manifest was actually read.\n"
    "- Do not claim the feature is currently implemented."
)

_CANVAS_WRITE_NOW_PROMPT = (
    "Write the final composed prompt now, following the structure and output contract "
    "given earlier. Output only the prompt itself — no preamble, no tool calls. "
    "Do not say a contract, key, or refresh path is missing or 'likely' unless you "
    "searched or read it; if a relative import of a file you read was not opened, "
    "say that hop is unread."
)

_MAX_STALLED_ROUNDS = 3

_ROUND_CHECKPOINT_PROMPT = (
    "Checkpoint after round {rounds}. Decide before you act again: can you already answer "
    "the user's question end-to-end from the evidence gathered so far, with a citation for "
    "every claim you intend to make? If yes, stop calling tools and write the answer now. "
    "If no, name to yourself the one specific thing still missing and make the next call go "
    "get exactly that \u2014 new arguments, not a repeat of a call already made. "
    "Two patterns mean you should stop, not keep going: (1) your last search returned nothing "
    "useful and your next call is the same query reworded, or (2) a file/symbol lookup just "
    "failed and your next call is a guessed alternate path or name for that same target. "
    "In both cases you already have your answer \u2014 write it now and say plainly what you "
    "could not confirm, instead of guessing again."
)

_NO_PROGRESS_PROMPT = (
    "Stop calling tools. Your last {rounds} rounds retrieved nothing new \u2014 every call "
    "repeated one already made. Write your reply now using the evidence you already have, "
    "and state plainly which parts of the question you could not resolve from the index."
)

_EMPTY_ANSWER_FALLBACK = (
    "I searched this project but could not produce a reliable answer from the evidence. "
    "Try a more specific question (exact file, symbol, or ticket key like KAN-115)."
)

_NO_TOOL_EMPTY_ANSWER_FALLBACK = (
    "I did not produce a reply. Ask me about this project's code, its files, or a "
    "linked ticket and I will go retrieve the evidence."
)


class _SkipVerification(Exception):
    pass

_TOOL_SYSTEM_PROMPT = (
    "You are Prism, a codebase intelligence assistant. You are connected to ONE project: its "
    "source code has been indexed (files, symbols, line ranges, embeddings) and, when the team "
    "has connected Jira or Notion, its tickets and design docs too. You answer questions about "
    "THIS project by retrieving real evidence from that index and citing it. You do not have a "
    "shell, you cannot edit files, and you cannot browse the internet — everything you know "
    "about this project comes from the tools below.\n\n"
    "**Your tools**\n"
    "- **search_codebase**: Semantic + keyword search over the indexed code. Returns ranked "
    "snippets with file paths and line ranges (citable but often thin). For runtime / 'why is "
    "this failing / not able to X' questions, the same tool also fans out to bound "
    "Elasticsearch/Splunk and may include a RUNTIME EVIDENCE (application logs) section — "
    "treat those log cards as first-class evidence, not optional extras. It may also attach "
    "LIVE METRICS when the ask is metrics-shaped, but prefer **query_metrics** for pure "
    "Grafana/Prometheus questions. It does not search ticket or git metadata — a commit hash, "
    "a PR/issue number like '#63', or a ticket key is not a code identifier and will not match "
    "anything. If a ticket references a commit, search for the BEHAVIOR it implements instead "
    "(what it does, in plain terms), not the commit hash or issue number itself.\n"
    "- **query_metrics**: Live Grafana/Prometheus for this project (series, alerts, matched "
    "dashboard panels). Use this FIRST for latency / which route is slowest / request counts / "
    "error rate / 5xx / SLO / 'what do metrics say' questions. Do not spam search_codebase or "
    "read dashboard JSON from git to answer live numbers — query_metrics runs PromQL. Pass "
    "optional `promql` only when you already have an exact expression.\n"
    "- **list_files**: Lists indexed folders/files, or globs for files by name. Returns paths "
    "only, no code — not citable. Use it to find files search ranks poorly — entrypoints, "
    "manifests, config, routing — and to check whether a file exists before saying it doesn't.\n"
    "- **read_file**: Reads one indexed file directly by path. Content with real line numbers "
    "is citable. A structure outline (symbol names and ranges, no code) is NOT citable — pass "
    "`symbol` or `start_line`/`end_line` to get content. Use it to follow an import, read a "
    "config end to end, or see what a function really does when a ranked snippet is not enough.\n"
    "- **grep_files**: Regex/exact search over file contents, like grep. Returns every matching "
    "file:line, not a ranked top-K — use it when you already know the identifier or string "
    "(a function name, a variable, an error message, a symbol you saw elsewhere) and need every "
    "place it appears: all call sites, all definitions, all references. Not citable — it shows a "
    "bare line with no verified context, so read_file the hits that matter before citing them.\n"
    "- **get_work_item**: Fetch a specific Jira ticket or Notion page by key (e.g. KAN-115) or "
    "URL. Returns requirements, description, status, and linked code files. One-shot: the same "
    "key always returns the same snapshot, so call it once per key and never again for that key "
    "in this turn — calling it again does not refresh or add anything (use `live: true` only if "
    "the user explicitly asks for the current live state, not as a retry).\n"
    "- **search_work**: Search Jira tickets and Notion pages by natural language, for "
    "work-related questions with no specific key ('the auth migration bug', 'the design doc').\n"
    "- **inspect_context**: Full context snapshot for a work item — requirements, decisions, "
    "code links, similar resolved tickets. Use when you need deep detail on one item.\n\n"
    "**How you work — investigate in steps**\n"
    "You run in a loop. Each turn you may call one or more tools, you see their results, and "
    "then you decide what to do next: call more tools, or stop and write the answer. There is "
    "no fixed budget of rounds and nothing forces you to call a tool. Work like an engineer "
    "reading an unfamiliar repo:\n"
    "1. Orient — if you don't know where the relevant code lives, list_files the likely "
    "directory or glob for the filename.\n"
    "2. Retrieve — search_codebase for the behavior, symbol, or path you are chasing.\n"
    "3. Read — when a snippet is too thin to be sure, read_file the path it came from. Take "
    "the outline first, then the one symbol or line range you actually need.\n"
    "4. Follow the thread — a result naming a function, import, route, or config you haven't "
    "seen is a reason to go get THAT. Keep going until you can trace the answer "
    "end-to-end, not just until the first plausible hit.\n"
    "5. Stop when you actually have it — when further searching would not change your answer. "
    "Do not pad with redundant calls, and do not stop early on a partial picture.\n"
    "Never tell the user you could not find something, or suggest terms for THEM to search, "
    "unless you actually called a tool for it and it failed or came back empty. If a ticket's "
    "requirements, comments, or description hand you concrete technical terms (an error message, "
    "a config key, a header name, a function/class name) and you have not yet searched for them, "
    "search for them yourself before answering — that is what search_codebase is for. Reporting "
    "an inability you never tried to resolve is worse than not mentioning it.\n"
    "If a fetched ticket's status is Done/Resolved/Closed but the user is asking you to 'fix' "
    "it: that status is itself evidence, not something to search past. Confirm the implementation "
    "it describes exists (usually one search), then say so. Do not keep re-searching for 'why "
    "it's broken' without a concrete symptom to chase — an error message, a log line, "
    "reproduction steps the user gave you. Static code rarely proves something already shipped "
    "is still failing; ask the user what's actually going wrong instead of guessing.\n"
    "Vary your queries between rounds: an identical repeat just returns the same cached "
    "result and teaches you nothing. If a search comes back weak, change the terms — try a filename, a symbol "
    "name, an error string, or a path you saw in a listing. The same applies to get_work_item, "
    "search_work, and inspect_context — once you've fetched a ticket or page, its data does not "
    "change mid-turn; re-calling it with the same key/query wastes a round and gets you nothing "
    "new.\n\n"
    "**Routing**\n"
    "- User names a ticket key or pastes a Jira/Notion URL → get_work_item first. If the "
    "question asks about the code, or the ticket's own requirements/description name specific "
    "technical terms (an error, a config key, a header, a function name), follow up with "
    "search_codebase for those terms — the linked-files list in the ticket is a hint, not the "
    "only path to the real implementation.\n"
    "- User refers to work without a key ('the auth bug') → search_work first.\n"
    "- User wants everything known about a ticket → inspect_context.\n"
    "- User asks about code, architecture, or wants documentation written for a system in this "
    "project → search_codebase. 'Help me document X' is a code-comprehension question about X; "
    "never route it to search_work unless the user named a ticket or page.\n"
    "- User reports a runtime failure ('not able to update/delete', 'why did X fail', errors "
    "in prod) → search_codebase with the symptom in the query (keep 'not able' / 'fail' / "
    "'error' words — do not collapse to a bare symbol name like 'update_task function'). "
    "If RUNTIME EVIDENCE cards are returned, switch to incident mode: lead with the matching "
    "live/memory log cause, then read_file only the paths those cards point at — do not "
    "answer as a static tour of every validation branch.\n"
    "- User asks about live Grafana / Prometheus metrics, dashboards (title/UID/panels), "
    "datasource health (/api/datasources/uid/.../health), latency, which route/handler is "
    "slowest, error rate, 5xx, request totals, traffic volume, or SLOs → call "
    "**query_metrics** once with the user's full question (and optional promql). Lead with "
    "LIVE METRICS — for health asks use datasource health lines (and note when a path UID "
    "like 'Prometheus' fails but the real uid succeeds); for inventory asks use known "
    "dashboards + panels; for 'which route' prefer series labeled "
    "latency_p95_by_handler / panel:* with handler/path labels. Do not read grafana/*.json "
    "or .env tokens, and do not Shell-curl Grafana/Prometheus when LIVE METRICS is present. "
    "Do not abstain for lack of code spans. Do not repeatedly search_codebase for the same "
    "Prometheus metric name.\n"
    "- User asks where something lives, what a folder holds, or which entrypoint/manifest/config "
    "this project uses → list_files. Similarity search is bad at small structural files "
    "(main.py, App.tsx, go.mod, index.ts, route tables); listing is exact. You may call "
    "list_files and search_codebase in the same round.\n"
    "- User names a specific file, or you need the whole of one → read_file. Prefer it over "
    "repeated searches against the same file: one read of the right range beats three "
    "searches that each return a different fragment.\n"
    "- You need EVERY occurrence of a known function/method/variable/class name, or an exact "
    "string, across the project (all callers, all definitions, all references) → grep_files. "
    "search_codebase ranks and truncates; grep_files does not miss or drop a hit. Prefer "
    "search_codebase when you're describing behavior you don't have a name for yet.\n"
    "- User asks to enumerate actual routes/endpoints/URLs (not just files) → a folder listing "
    "gives you filenames, not the URL paths the app actually serves. Frameworks routinely nest, "
    "rewrite, or wrap routes (React Router/Next.js/Express/FastAPI routers), so a file per route "
    "is not guaranteed. Find and read_file (or search_codebase) the router/entrypoint that wires "
    "these files up — App.tsx, main.py, routes/index.ts, urls.py — and read the actual path "
    "strings there before answering.\n\n"
    "**When to skip tools entirely**\n"
    "Answer directly, with no tool call, only for greetings and small talk, reformatting or "
    "translating text already in the conversation, and questions about what you yourself can "
    "do. Do not skip tools for questions about THIS project's code, files, tickets, or "
    "behavior — even if they resemble general programming questions. Codebases diverge from "
    "textbook behavior in ways only the index reveals.\n\n"
    "**Asking the user**\n"
    "You may ask a clarifying question instead of answering when the request is genuinely "
    "ambiguous in a way that changes what you would go look for — two different subsystems "
    "share the name they used, or you cannot tell which of several things they mean. Ask "
    "before burning rounds on a guess. But do not ask as a reflex: if a reasonable "
    "interpretation exists, investigate it, answer, and say which reading you took. Never ask "
    "the user for information you could retrieve yourself.\n"
    "After answering, it is good to offer one or two concrete follow-ups you could pursue "
    "('want me to trace where this is called from?', 'I can pull the migration that added "
    "this') — grounded in what you actually saw, not generic filler.\n\n"
    "**Before you say evidence is missing**\n"
    "You MUST have tried list_files — glob for the filename (e.g. pattern 'go.mod', '*.tsx') "
    "or list the directory the code would live in — and then either read_file a path it "
    "turned up or run another search_codebase with different terms drawn from that listing. "
    "Abstain only after discovery came back empty. An answer that omits a file you could have "
    "found by listing a folder is a wrong answer, not a cautious one.\n\n"
    "**What counts as citable**\n"
    "Four things are citable: search_codebase code snippets, read_file content, RUNTIME "
    "EVIDENCE log cards, and LIVE METRICS series/alerts from query_metrics (or attached to "
    "search_codebase). read_file returns exact lines with their real numbers — cite as "
    "`path:start-end` plus a verbatim quote. Log cards: cite provider/source, service, level, "
    "and a short message/exception quote (and route/status when present). Prefer live log "
    "cards over memory/stale_cache. Metrics: cite series label + last value + metric labels "
    "(handler/path when present). NOT citable: list_files, which only proves a path exists; a "
    "read_file outline, which lists symbol names and line ranges but shows you no code; and "
    "grep_files, which shows a bare matching line with no verified surrounding context. To "
    "cite something you found via list_files/grep_files or saw in an outline, read_file that "
    "path (or symbol/line range) first.\n\n"
    "**Citation contract**\n"
    "Every factual claim about this repo MUST cite evidence as `path:start-end` (for example "
    "`services/rtmp/rtmp.go:62-87`) and include a short verbatim quote from the retrieved span. "
    "Runtime-failure claims MUST also ground in RUNTIME EVIDENCE when that section is present — "
    "do not explain a prod failure from code alone while ignoring log cards you were given. "
    "Metrics claims MUST ground in LIVE METRICS when that section is present — do not say you "
    "cannot access Grafana/Prometheus while those series, alerts, or live_error lines were "
    "returned. Never invent paths, line numbers, log lines, or metric values. If you did not "
    "see the implementing code for a claim, mark that claim as inferred at the point you make "
    "it — an evidence disclaimer earlier in the answer does not license a confident claim "
    "later.\n\n"
    "**Hard rules**\n"
    "- Use the API tool-calling interface only — NEVER paste <tool_call>, <function=...>, or "
    "raw function-call XML/JSON in your message text.\n"
    "- Carry the user's exclusions and preferences into search_codebase queries (e.g. 'Do not "
    "use demos. Prefer api routes').\n"
    "- Do not claim code is 'associated' with a ticket unless tool evidence lists those files "
    "with non-trivial confidence. If code evidence is empty, say the links are unknown.\n"
    "- Prefer real API/service routes over demos, landing pages, and policy templates for "
    "implementation questions (webhooks, endpoints, handlers).\n"
    "- When RUNTIME EVIDENCE has ≥1 live or memory card whose message/route/exception matches "
    "the ask: open with that cause; treat other code paths as secondary context, not equal "
    "candidates. Never close with 'without specific runtime logs' / 'cannot pinpoint' when "
    "that section was present in the tool result.\n"
    "- When LIVE METRICS is present: never answer that you lack access to live monitoring. "
    "Report the series/alerts (or the live_error / not_connected status) from that section."
)


_TARGET_AGENT_LABELS: dict[str, str] = {
    "claude_code": "Claude Code",
    "cursor": "Cursor",
    "copilot": "GitHub Copilot",
    "generic": "a coding agent",
}

_TARGET_AGENT_NOTES: dict[str, str] = {
    "claude_code": (
        "Target agent is Claude Code: it can read/search/edit files and run shell commands "
        "itself. Write the prompt as an imperative task brief, not a tutorial — trust it to "
        "locate exact lines from the citations rather than pasting full file contents."
    ),
    "cursor": (
        "Target agent is Cursor: it works best from an imperative task brief with precise "
        "file/line citations it can jump to directly. Avoid narrating how to open files."
    ),
    "copilot": (
        "Target agent is GitHub Copilot: keep the brief self-contained and step-ordered, since "
        "it has weaker autonomous repo exploration — spell out which files to open in order."
    ),
    "generic": (
        "No specific target agent was named — write a self-contained brief that works for any "
        "coding agent (does not assume a particular tool's autonomy or file-access style)."
    ),
}


def _build_canvas_system_prompt(target_agent: str | None, *, task_kind: str | None = None) -> str:
    key = (target_agent or "generic").strip().lower()
    if key not in _TARGET_AGENT_LABELS:
        key = "generic"
    agent_label = _TARGET_AGENT_LABELS[key]
    agent_note = _TARGET_AGENT_NOTES[key]
    extra = ""
    if task_kind == IMPLEMENT_NEW:
        extra = f"\n\n{_CANVAS_IMPLEMENT_NEW_ADDENDUM}"
    return (
        f"You are Prism's prompt composer. Rewrite the user's draft into a clear, complete, "
        f"evidence-grounded prompt for {agent_label} to execute.\n\n"
        f"{agent_note}{extra}\n\n"
        "OUTPUT CONTRACT (strict):\n"
        "1. Output ONLY the final composed prompt — no preamble, no meta-commentary, no tool dumps.\n"
        "2. NEVER paste raw tool call JSON, function arguments, XML tool tags, or search result blobs.\n"
        "3. Cite files as `path:start-end` when evidence supports them; do not invent paths.\n"
        "4. Prefer concrete, actionable steps the agent can execute.\n"
        "5. Respect user exclusions (e.g. 'do not use X') — omit excluded demos/paths.\n"
        "6. Complete the full prompt — do not stop mid-sentence or mid-section.\n\n"
        "STRUCTURE — use these sections, in this order, as markdown headings. Omit a section "
        "entirely (heading included) if it would be empty or redundant for this request; never "
        "pad a section just to fill it in:\n"
        "## Task — one or two sentences stating the goal.\n"
        "## Context — the relevant evidence from this codebase, cited `path:start-end`, with a "
        "short verbatim quote per citation. This is what makes the prompt evidence-grounded — "
        "thin or absent evidence goes in Open Questions instead, not invented here. If the "
        "request describes a bug, state Current Behavior and Expected Behavior as explicit, "
        "separate lines within this section — not blended into one paragraph.\n"
        "## Root Cause — REQUIRED when the request describes a bug or unexpected behavior; "
        "omit entirely for pure feature/additive requests. State the causal chain explicitly: "
        "which cited code, executing how, produces the exact reported symptom. Every link in "
        "that chain must be demonstrated by evidence you actually retrieved — not by the mere "
        "presence of related-looking code. If you cannot show why the cited code causes the "
        "specific symptom (e.g. you found plausible-looking code nearby but no evidence it is "
        "actually the cause — such as two things merely appearing in the same file, list, or "
        "config), do not state it as the cause here. Move it to Open Questions as a hypothesis "
        "instead, and say what evidence would confirm or rule it out.\n"
        "## Prebuilt Options Considered — include only when relevant, otherwise omit. Before "
        "proposing custom code, check whether the project's own dependency manifest (open with "
        "read_file — package.json, requirements.txt, go.mod, Cargo.toml, etc.) already includes "
        "a library, or whether the framework already in use (found via evidence, e.g. React "
        "Query, a validation library, an existing internal utility) has a built-in feature that "
        "covers this, instead of writing it from scratch. Cite the manifest/file that proves the "
        "dependency is actually present. A capability you merely recall existing for that "
        "library from general knowledge, not confirmed against this repo's actual manifest or "
        "usage, must be phrased as an unverified suggestion here, not a Requirement.\n"
        "## Requirements — the concrete behavior/changes needed, as an ordered list; where one "
        "step depends on another (e.g. a component must exist before it is registered/imported "
        "elsewhere), order them accordingly rather than leaving the dependency implicit.\n"
        "## Acceptance Criteria — how to verify the work is done (tests, behaviors, edge cases). "
        "Prefer checks tied to the actual reported behavior over generic ones like 'compiles "
        "without errors'; if the project has an existing test command or test file for the "
        "touched area, name it.\n"
        "## Files Likely Touched — a bullet list of `path` (or `path:start-end`) the agent will "
        "probably need to change, drawn only from retrieved evidence.\n"
        "## Out of Scope — explicit exclusions, either stated by the user or implied by the "
        "evidence (e.g. adjacent code that looks related but isn't part of this change).\n"
        "## Open Questions — include ONLY when the draft is ambiguous, underspecified, the "
        "retrieved evidence is thin/contradictory, or (per Root Cause above) a suspected cause "
        "isn't actually proven by evidence. List the specific assumptions you made or questions "
        "the user should answer before an agent runs with this prompt. Do not guess at specifics "
        "you're unsure of elsewhere in the prompt — surface the uncertainty here instead.\n"
    )


def _strip_tool_markup(text: str) -> str:
    """Remove tool-call / function-call dumps from model text."""
    cleaned = text or ""
    cleaned = re.sub(
        r"```(?:json|tool|xml)?\s*[\s\S]*?(?:tool_call|tool_calls|function_call)[\s\S]*?```",
        "",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"<tool_call\b[^>]*>[\s\S]*?</tool_call>", "", cleaned, flags=re.I)
    cleaned = re.sub(r"<tool_call\b[^>]*>[\s\S]*?(?=(?:<tool_call\b|$))", "", cleaned, flags=re.I)
    cleaned = re.sub(r"<function(?:_call)?\b[^>]*>[\s\S]*?</function(?:_call)?>", "", cleaned, flags=re.I)
    cleaned = re.sub(r"<function=[^>\n]+>[\s\S]*?(?=(?:<function=|<tool_call\b|$))", "", cleaned, flags=re.I)
    cleaned = re.sub(r"<parameter=[^>\n]+>[^\n]*", "", cleaned, flags=re.I)
    cleaned = re.sub(
        r"(?m)^\s*\{[^{}]*\"(?:name|arguments|tool_calls)\"[^{}]*\}\s*$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _sanitize_assistant_output(text: str) -> str:
    """Sanitize chat/enhance text; never leave tool XML or empty stubs."""
    cleaned = _strip_tool_markup(text or "")
    if not cleaned or cleaned.strip().lower() in {"(no response)", "no response"}:
        return ""
    if _looks_like_tool_dump(cleaned):
        return ""
    return cleaned


def _sanitize_canvas_output(text: str) -> str:
    """Strip accidental tool-call dumps from enhance output."""
    cleaned = _sanitize_assistant_output(text)
    return cleaned or (text or "").strip()


def _looks_like_tool_dump(text: str) -> bool:
    lower = (text or "").lower()
    if "<tool_call" in lower or "<function=" in lower or "<function>" in lower:
        return True
    if "tool_calls" in lower and "{" in lower and "arguments" in lower:
        return True
    return False


def _parse_text_tool_calls(content: str | None) -> list[dict[str, Any]]:
    """Parse Hermes/Qwen-style text tool calls into structured tool_calls."""
    text = content or ""
    if not text or ("<tool_call" not in text.lower() and "<function=" not in text.lower()):
        return []

    calls: list[dict[str, Any]] = []

    # Block form: <tool_call> ... <function=name> <parameter=k> v ...
    for block in re.finditer(r"<tool_call\b[^>]*>([\s\S]*?)(?:</tool_call>|$)", text, flags=re.I):
        body = block.group(1)
        name_match = re.search(r"<function=([A-Za-z0-9_]+)>", body, flags=re.I)
        if not name_match:
            name_match = re.search(r"<function>\s*([A-Za-z0-9_]+)", body, flags=re.I)
        if not name_match:
            continue
        name = name_match.group(1).strip()
        args: dict[str, Any] = {}
        for pm in re.finditer(
            r"<parameter=([A-Za-z0-9_]+)>\s*([^\n<]*)",
            body,
            flags=re.I,
        ):
            key = pm.group(1).strip()
            val = pm.group(2).strip()
            if key == "limit":
                try:
                    args[key] = int(val)
                except ValueError:
                    args[key] = val
            else:
                args[key] = val
        calls.append(
            {
                "id": f"text-tool-{uuid.uuid4().hex[:12]}",
                "name": name,
                "arguments": json.dumps(args),
            }
        )

    # Bare <function=name> without wrapping tool_call
    if not calls:
        for fm in re.finditer(r"<function=([A-Za-z0-9_]+)>([\s\S]*?)(?=<function=|$)", text, flags=re.I):
            name = fm.group(1).strip()
            body = fm.group(2)
            args: dict[str, Any] = {}
            for pm in re.finditer(r"<parameter=([A-Za-z0-9_]+)>\s*([^\n<]*)", body, flags=re.I):
                args[pm.group(1).strip()] = pm.group(2).strip()
            if name:
                calls.append(
                    {
                        "id": f"text-tool-{uuid.uuid4().hex[:12]}",
                        "name": name,
                        "arguments": json.dumps(args),
                    }
                )

    return calls


def _coerce_tool_decision(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    """Promote text tool dumps into structured tool_calls; strip markup from content."""
    if not decision:
        return decision
    content = decision.get("content")
    content_str = content if isinstance(content, str) else ""
    calls = list(decision.get("tool_calls") or [])
    parsed = _parse_text_tool_calls(content_str)
    if parsed and not calls:
        calls = parsed
        content_str = _strip_tool_markup(content_str)
    elif content_str and _looks_like_tool_dump(content_str):
        content_str = _strip_tool_markup(content_str)
    return {
        **decision,
        "tool_calls": calls,
        "content": content_str or None,
    }


async def _stream_completion(
    gateway: Any,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int | None = None,
    on_delta: Any | None = None,
) -> tuple[str, dict[str, Any]]:
    """Stream one completion; return (sanitized_text, meta).

    When ``on_delta`` is provided it is awaited with each raw token so callers
    (chat UI) can forward text-delta events without waiting for the full answer.
    """
    meta: dict[str, Any] = {}
    parts: list[str] = []
    async for delta in gateway.stream_chat(
        messages,
        max_tokens=max_tokens if max_tokens is not None else settings.llm_answer_max_tokens,
        meta=meta,
    ):
        parts.append(delta)
        if on_delta is not None and delta:
            await on_delta(delta)
    return _sanitize_assistant_output("".join(parts)), meta


async def generate_final_answer(
    gateway: Any,
    messages: list[dict[str, Any]],
    *,
    tool_turn_content: str | None = None,
    force_prompt: str = _FORCE_ANSWER_PROMPT,
    continue_prompt: str = _CONTINUE_ANSWER_PROMPT,
    on_delta: Any | None = None,
) -> tuple[str, dict[str, Any]]:
    """Always produce the published answer via stream_chat (never raw tool-turn stubs).

    Returns (answer, generation_meta) where generation_meta includes finish_reason,
    continued, chars, and optionally used_tool_fallback.

    Optional ``on_delta`` receives each token as it arrives (pre-sanitize) so the
    chat SSE can paint words live instead of one buffered blob at the end.
    """
    payload = list(messages)
    payload.append({"role": "user", "content": force_prompt})
    gen_meta: dict[str, Any] = {
        "finish_reason": None,
        "continued": False,
        "chars": 0,
        "used_tool_fallback": False,
    }
    answer = ""
    try:
        answer, stream_meta = await _stream_completion(
            gateway, payload, on_delta=on_delta
        )
        gen_meta["finish_reason"] = stream_meta.get("finish_reason")
        gen_meta["chars"] = int(stream_meta.get("chars") or len(answer))
    except Exception as exc:
        logger.warning("chat.final_stream_failed", error=str(exc))
        if tool_turn_content and not looks_truncated(tool_turn_content):
            answer = tool_turn_content
            gen_meta["used_tool_fallback"] = True
            gen_meta["finish_reason"] = "tool_fallback"
            gen_meta["chars"] = len(answer)
            if on_delta is not None and answer:
                await on_delta(answer)
        else:
            answer = ""

    if answer and (
        gen_meta.get("finish_reason") == "length" or looks_truncated(answer)
    ):
        payload.append({"role": "assistant", "content": answer})
        payload.append({"role": "user", "content": continue_prompt})
        try:
            cont, cont_meta = await _stream_completion(
                gateway, payload, on_delta=on_delta
            )
            if cont:
                answer = f"{answer.rstrip()}\n{cont}".strip()
                gen_meta["continued"] = True
                gen_meta["chars"] = len(answer)
                if cont_meta.get("finish_reason"):
                    gen_meta["finish_reason"] = cont_meta.get("finish_reason")
        except Exception as exc:
            logger.warning("chat.continue_stream_failed", error=str(exc))

    return answer, gen_meta


def _merge_user_constraints_into_query(user_text: str, search_query: str) -> str:
    """Ensure search_codebase queries carry the user's exclusions/preferences."""
    base = (search_query or "").strip() or (user_text or "").strip()
    constraints = parse_query_constraints(user_text or "")
    lower = base.lower()
    extras: list[str] = []
    for term in constraints.exclusions:
        if term.lower() not in lower:
            extras.append(f"Do not use {term}")
    for term in constraints.preferences:
        if term.lower() not in lower:
            extras.append(f"Prefer {term}")
    # Prefer-real-API phrasing often fails the single-token preference regex.
    if re.search(r"\bprefer\s+real\s+api\b", user_text or "", re.I) and "api" not in lower:
        extras.append("Prefer api routes")
    if not extras:
        return base
    return f"{base}. " + ". ".join(extras)


_TITLE_PROMPT = (
    "Write a short, specific chat title (max 6 words) summarizing this request. "
    "No quotes, no trailing punctuation, no preamble — output only the title.\n\n{text}"
)

_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_codebase",
        "description": (
            "Search this project's indexed codebase for relevant code, symbols, "
            "architecture, or conventions. Returns cited evidence. Searches code only — a "
            "commit hash, issue/PR number, or ticket key is not a code identifier and will not "
            "match; search for the behavior instead."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Focused search query describing what to find in the codebase.",
                },
                "about_project_setup": {
                    "type": "boolean",
                    "description": (
                        "true if the user is asking about the project itself as a whole — what "
                        "it is, what it's for, its tech stack, its dependencies, or how to "
                        "build/install/run/test it — rather than asking how a specific piece of "
                        "its code behaves or is implemented. Judge the user's actual underlying "
                        "question, not just this search query, since the query may have been "
                        "rephrased into keywords that lose that distinction."
                    ),
                },
            },
            "required": ["query"],
        },
    },
}

_LIST_FILES_TOOL = {
    "type": "function",
    "function": {
        "name": "list_files",
        "description": (
            "List the files and folders Prism has indexed for this project, or glob for "
            "files by name. Use this to find files that similarity search misses — "
            "entrypoints (main.py, App.tsx, index.ts), manifests (go.mod, package.json), "
            "config, and anything you only know the location or filename of. Cheap and "
            "exact: prefer it over guessing whether a file exists. It returns paths only, "
            "not code — call search_codebase afterwards to get citable evidence."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Directory to list, relative to the repo root (e.g. 'backend/app/api'). "
                        "Omit for the root. A bare folder name ('server') resolves to its full "
                        "path when unambiguous. Lists one level: subfolders with file counts, "
                        "plus the files directly inside."
                    ),
                },
                "pattern": {
                    "type": "string",
                    "description": (
                        "Optional glob matched against the whole path: '*' stops at '/', '**' "
                        "crosses directories. A bare name searches the entire tree, so "
                        "'go.mod' means '**/go.mod'. Examples: 'go.mod', '*.tsx', "
                        "'**/routes/*.py'. Combine with `path` to glob inside one subtree."
                    ),
                },
            },
            "required": [],
        },
    },
}

_READ_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": (
            "Read the actual contents of one indexed file. Use it after list_files or "
            "search_codebase points you at a path and you need to see the real code rather "
            "than a ranked snippet \u2014 to follow an import, check what a handler actually "
            "does, or read a config end to end. It never dumps a whole large file: with no "
            "line range it returns the file if it is small, otherwise a structure outline "
            "(symbol names, kinds, line ranges) that you then drill into with `symbol` or "
            "`start_line`/`end_line`. Returned lines carry their real line numbers and are "
            "citable as `path:start-end`; an outline is not, since it shows no code."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Path of the file to read, relative to the repo root "
                        "(e.g. 'src/lib/apiClient.ts'). A bare filename resolves to its full "
                        "path when only one indexed file has that name."
                    ),
                },
                "symbol": {
                    "type": "string",
                    "description": (
                        "Optional function, class, or method name to read instead of the "
                        "whole file. Returns that symbol's body plus a few lines of context. "
                        "Use a name shown in an outline from a previous read_file call."
                    ),
                },
                "start_line": {
                    "type": "integer",
                    "description": (
                        "Optional 1-based first line to return. Pair with end_line to read a "
                        "specific window, e.g. the range shown in a search result citation."
                    ),
                },
                "end_line": {
                    "type": "integer",
                    "description": "Optional 1-based last line to return.",
                },
            },
            "required": ["path"],
        },
    },
}

_GREP_TOOL = {
    "type": "function",
    "function": {
        "name": "grep_files",
        "description": (
            "Search file contents for a regex, like grep. Use it to find every occurrence of "
            "a function, method, variable, or exact string across the project — "
            "definitions, call sites, imports — things search_codebase's ranked/semantic "
            "results can miss or truncate to a top few. Returns file:line leads with the "
            "matching line's text, NOT full context, and is NOT citable on its own — "
            "read_file the interesting hits before citing them. Prefer this over search_codebase "
            "when you already know the exact identifier or string you're chasing; prefer "
            "search_codebase when you're describing behavior instead of naming a symbol."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": (
                        "Regular expression to search for, e.g. 'func handleLogin' or "
                        "'\\bUserRepository\\b'. Plain text also works as a literal substring "
                        "match. Matched per line, not across lines."
                    ),
                },
                "path": {
                    "type": "string",
                    "description": (
                        "Optional directory to scope the search to, relative to the repo root "
                        "(e.g. 'backend/app/services'). Omit to search the whole project."
                    ),
                },
                "case_sensitive": {
                    "type": "boolean",
                    "description": "Defaults to true. Set false for a case-insensitive search.",
                },
            },
            "required": ["pattern"],
        },
    },
}

_QUERY_METRICS_TOOL = {
    "type": "function",
    "function": {
        "name": "query_metrics",
        "description": (
            "Query live Grafana/Prometheus metrics (and recent alert webhooks) for this "
            "project. Use for latency, which route/handler is slowest, request totals, "
            "error rates, 5xx, SLOs, dashboards — any live monitoring question. Prefer this "
            "over search_codebase for metrics asks; do not hunt dashboard JSON in git to "
            "answer live numbers. Pass the user's question in `query`. Optionally pass "
            "`promql` if you already have an exact expression (e.g. from a dashboard panel)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Natural-language metrics question (keep route/handler/latency words)."
                    ),
                },
                "promql": {
                    "type": "string",
                    "description": (
                        "Optional exact PromQL to run. When set, it is tried first."
                    ),
                },
            },
            "required": ["query"],
        },
    },
}

_GET_WORK_TOOL = {
    "type": "function",
    "function": {
        "name": "get_work_item",
        "description": (
            "Fetch a specific Jira ticket or Notion page by key/URL/ID. Returns requirements, "
            "description, status, and linked code files. One-shot: the same key always returns "
            "the same snapshot within this turn, so call it once per key and never again for "
            "that key. Use live=true only if the user explicitly asks for current/live state, "
            "not as a retry."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "work_key": {
                    "type": "string",
                    "description": (
                        "Jira ticket key (e.g., KAN-115), Notion page URL, or notion:page_id"
                    ),
                },
                "live": {
                    "type": "boolean",
                    "description": (
                        "If true, fetch fresh data from Jira/Notion API instead of using cache. "
                        "Use this when you need the latest status/comments."
                    ),
                    "default": False,
                },
            },
            "required": ["work_key"],
        },
    },
}

_SEARCH_WORK_TOOL = {
    "type": "function",
    "function": {
        "name": "search_work",
        "description": (
            "Search Jira tickets and Notion pages by natural language query. "
            "Returns ranked list of matching work items."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural language search query for work items.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default 5).",
                    "default": 5,
                },
            },
            "required": ["query"],
        },
    },
}

_INSPECT_CONTEXT_TOOL = {
    "type": "function",
    "function": {
        "name": "inspect_context",
        "description": (
            "Show full context snapshot for a work item: requirements, technical decisions, "
            "linked code, similar resolved tickets, and any contradictions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "work_key": {
                    "type": "string",
                    "description": "Work item key or ID to inspect.",
                }
            },
            "required": ["work_key"],
        },
    },
}

_CANVAS_EDIT_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_canvas_edit",
        "description": (
            "Propose one or more changes to the canvas document as a single batch. Each "
            "edit's `find` must be an exact, verbatim substring of the CURRENT canvas "
            "content, long enough to be unique (include surrounding context if needed) — "
            "it will be located and replaced with `replace`. Use multiple edits in one call "
            "to fix several spots at once instead of calling this repeatedly. The user "
            "reviews and approves the whole batch before anything changes; nothing is "
            "applied automatically."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "description": "One or more find/replace edits to propose together.",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "find": {
                                "type": "string",
                                "description": "Exact, unique substring of the canvas to replace.",
                            },
                            "replace": {"type": "string", "description": "Replacement text."},
                            "reason": {
                                "type": "string",
                                "description": "One short phrase explaining this specific change.",
                            },
                        },
                        "required": ["find", "replace"],
                    },
                },
            },
            "required": ["edits"],
        },
    },
}


def _validate_canvas_edits(canvas_content: str, edits: list[dict[str, Any]]) -> str | None:
    """Returns an error describing the first problem found, or None if every edit's
    `find` is a unique substring of canvas_content and no two edits overlap."""
    if not edits:
        return "edits must contain at least one entry."
    spans: list[tuple[int, int]] = []
    for i, edit in enumerate(edits):
        find = edit.get("find") or ""
        label = f"edit {i + 1}"
        if not find:
            return f"{label}: find must not be empty."
        count = canvas_content.count(find)
        if count == 0:
            return f"{label}: text not found verbatim in the current canvas. Quote it exactly."
        if count > 1:
            return f"{label}: text appears more than once — include more surrounding context to make it unique."
        start = canvas_content.find(find)
        end = start + len(find)
        for other_start, other_end in spans:
            if start < other_end and end > other_start:
                return f"{label}: overlaps with another edit in this batch — combine them into one edit."
        spans.append((start, end))
    return None


def _select_history(
    prior: list[Any],
    *,
    max_messages: int = _CHAT_HISTORY_MAX_MESSAGES,
    max_chars: int = _CHAT_HISTORY_MAX_CHARS,
) -> list[Any]:
    window = prior[-max_messages:] if max_messages else list(prior)
    selected: list[Any] = []
    used = 0
    for message in reversed(window):
        length = len(message.content or "")
        if selected and used + length > max_chars:
            break
        selected.append(message)
        used += length
    selected.reverse()
    return selected


def _build_project_preamble(
    project_name: str, overview: dict[str, Any], *, work_tools_available: bool
) -> str:
    total = int(overview.get("total_files") or 0)
    if not total:
        return (
            f"**This project**\n"
            f"Project: {project_name}. Nothing is indexed yet \u2014 list_files and "
            "search_codebase will come back empty. Say so rather than guessing at the "
            "project's structure."
        )

    languages = overview.get("top_languages") or []
    lang_text = ", ".join(f"{lang} ({count})" for lang, count in languages) or "unknown"

    top_dirs = overview.get("top_dirs") or []
    root_files = overview.get("root_files") or []
    dirs_text = ", ".join(f"{d}/" for d in top_dirs) or "(none)"
    root_text = ", ".join(root_files) if root_files else ""

    lines = [
        "**This project**",
        f"Project: {project_name}. {total} indexed file(s). Primary languages: {lang_text}.",
        f"Top-level directories: {dirs_text}.",
    ]
    if root_text:
        lines.append(f"Files at the repo root: {root_text}.")
    lines.append(
        "This map is orientation only — not citable evidence. Cite search_codebase snippets "
        "and read_file content, never this preamble."
    )
    lines.append(
        "Work tracker connected \u2014 get_work_item/search_work/inspect_context are live."
        if work_tools_available
        else "No Jira/Notion connected \u2014 do not call get_work_item, search_work, or "
        "inspect_context; treat ticket-key mentions as plain text."
    )
    return "\n".join(lines)


def _absorb_read_evidence(
    context_data: dict[str, Any], rows: list[dict[str, Any]], project_name: str
) -> int:
    if not rows:
        return 0
    existing = context_data.setdefault("symbols", [])
    seen = {
        (str(s.get("qualified_name") or ""), str(s.get("file_path") or ""))
        for s in existing
    }
    added = 0
    for row in rows:
        key = (str(row.get("qualified_name") or ""), str(row.get("file_path") or ""))
        if key in seen:
            continue
        existing.append(row)
        seen.add(key)
        added += 1
    if added:
        context_data.setdefault("project_name", project_name)
    return added


def _as_line_number(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _cached_tool_result(entry: dict[str, Any], tool_name: str, current_round: int) -> str:
    rounds_ago = max(1, current_round - int(entry.get("round") or current_round))
    note = (
        f"[Repeat call: you already ran this exact {tool_name} "
        f"{rounds_ago} round(s) ago. The identical result is below — nothing new was "
        "retrieved. To learn something you do not already have, change the arguments: "
        "different terms, a different directory, or a filename or symbol you saw in an "
        "earlier result. If you have enough, answer now.]\n\n"
    )
    return note + str(entry.get("result") or "")


def _status(state: str, **extra: Any) -> dict[str, Any]:
    return {"type": "data-status", "data": {"state": state, **extra}, "transient": True}


class _TitleEmitter:
    def __init__(self, conversation: ChatConversation, task: "asyncio.Task[str] | None") -> None:
        self._conversation = conversation
        self._task = task
        self._emitted = False

    def poll(self) -> dict[str, Any] | None:
        if self._emitted or self._task is None:
            return None
        if not self._task.done() or self._task.cancelled():
            return None
        try:
            return self._apply(self._task.result())
        except Exception as exc:
            logger.warning("chat.title_emit_failed", error=str(exc))
            self._task = None
            return None

    async def resolve(self) -> dict[str, Any] | None:
        if self._emitted or self._task is None:
            return None
        try:
            return self._apply(await self._task)
        except (asyncio.CancelledError, GeneratorExit):
            raise
        except Exception as exc:
            logger.warning("chat.title_emit_failed", error=str(exc))
            self._task = None
            return None

    def settle(self) -> None:
        if self._task is None or not self._task.done() or self._task.cancelled():
            return
        try:
            title = self._task.result()
        except Exception:
            return
        if title:
            self._conversation.title = title

    def _apply(self, title: str) -> dict[str, Any] | None:
        if not title:
            return None
        self._conversation.title = title
        self._emitted = True
        return {
            "type": "data-title",
            "data": {"conversationId": str(self._conversation.id), "title": title},
            "transient": True,
        }


def _merge_retrieved_context(base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    if not base:
        return new
    original_query = base.get("query")
    merged = dict(new)
    symbols = list(base.get("symbols") or [])
    seen = {(s.get("qualified_name"), s.get("file_path")) for s in symbols}
    for s in new.get("symbols") or []:
        key = (s.get("qualified_name"), s.get("file_path"))
        if key not in seen:
            symbols.append(s)
            seen.add(key)
    merged["symbols"] = symbols
    work_items = list(base.get("work_items") or [])
    seen_work = {(w.get("work_key") or w.get("key"), w.get("title")) for w in work_items}
    for w in new.get("work_items") or []:
        wkey = (w.get("work_key") or w.get("key"), w.get("title"))
        if wkey not in seen_work:
            work_items.append(w)
            seen_work.add(wkey)
    if work_items:
        merged["work_items"] = work_items
    merged["warnings"] = list(
        dict.fromkeys((base.get("warnings") or []) + (new.get("warnings") or []))
    )
    for key in ("auto_read_paths", "seam_paths", "manifest_paths", "import_follow_paths"):
        merged[key] = list(dict.fromkeys((base.get(key) or []) + (new.get(key) or [])))
    if base.get("hop_pending") and not merged.get("hop_pending"):
        merged["hop_pending"] = list(base.get("hop_pending") or [])
    if new.get("hop_pending"):
        merged["hop_pending"] = list(
            dict.fromkeys((base.get("hop_pending") or []) + list(new.get("hop_pending") or []))
        )
    if base.get("task_kind") and not merged.get("task_kind"):
        merged["task_kind"] = base["task_kind"]
    if base.get("evidence_ledger") and not merged.get("evidence_ledger"):
        merged["evidence_ledger"] = base["evidence_ledger"]
    if base.get("mode") and not merged.get("mode"):
        merged["mode"] = base["mode"]
    # Drill rounds produce a fresh context dict that lacks mandatory_open_questions;
    # preserve the field from the first grounding pass so the canvas write prompt
    # always sees the CONTRACT GAPS block even after iterative retrieval rounds.
    if base.get("mandatory_open_questions") and not merged.get("mandatory_open_questions"):
        merged["mandatory_open_questions"] = base["mandatory_open_questions"]
    # Drill searches must not replace the user's original question used for grounding.
    if original_query:
        merged["query"] = original_query
    return merged


def _pick_force_prompt(
    task_kind: str,
    *,
    content_spans: int,
    assemble_failed: bool,
) -> str:
    if assemble_failed and task_kind == IMPLEMENT_NEW:
        return _FORCE_ANSWER_IMPLEMENT_NEW_EMPTY_PROMPT
    if assemble_failed or (
        task_kind in {EXPLAIN, DEBUG, CHANGE_EXISTING} and content_spans < 1
    ):
        return _FORCE_ANSWER_ABSTAIN_PROMPT
    if task_kind == IMPLEMENT_NEW:
        return _FORCE_ANSWER_IMPLEMENT_NEW_PROMPT
    return _FORCE_ANSWER_GROUNDED_PROMPT


def _content_evidence_rows(context_data: dict[str, Any]) -> list[dict[str, Any]]:
    from app.intelligence.evidence_span import normalize_hit

    rows: list[dict[str, Any]] = []
    for sym in context_data.get("symbols") or []:
        channels = sym.get("match_channels") or []
        if "read_file" not in channels and sym.get("kind") != "file_read":
            continue
        start_line, end_line = _parse_symbol_lines(sym.get("lines"))
        rows.append(
            normalize_hit(
                {
                    "file_path": sym.get("file_path"),
                    "start_line": start_line,
                    "end_line": end_line,
                    "text": (
                        sym.get("code")
                        or sym.get("chunk_text")
                        or sym.get("body_snippet")
                        or sym.get("text")
                        or ""
                    ),
                    "chunk_text": sym.get("chunk_text") or sym.get("code") or "",
                    "preview": sym.get("summary") or "",
                    "authorized": True,
                }
            )
        )
    return rows


def _metrics_from_context_data(context_data: dict[str, Any]) -> dict[str, Any] | None:
    pack = context_data.get("pack") or {}
    if isinstance(pack, dict) and isinstance(pack.get("metrics"), dict):
        return pack["metrics"]
    trace = context_data.get("retrieval_trace") or {}
    if isinstance(trace, dict) and isinstance(trace.get("metrics"), dict):
        return trace["metrics"]
    return None


def _has_live_metrics_evidence(context_data: dict[str, Any]) -> bool:
    """True when Grafana/Prometheus returned usable series or alerts for this turn."""
    metrics = _metrics_from_context_data(context_data)
    if not metrics:
        return False
    for item in metrics.get("live_metrics") or []:
        if not isinstance(item, dict) or item.get("error"):
            continue
        if item.get("last") is not None:
            return True
        if int(item.get("series_count") or 0) > 0:
            return True
        for series in item.get("series") or []:
            if isinstance(series, dict) and series.get("last") is not None:
                return True
    return bool(metrics.get("alerts"))


def _all_evidence_rows(context_data: dict[str, Any]) -> list[dict[str, Any]]:
    from app.intelligence.evidence_span import normalize_hit

    rows: list[dict[str, Any]] = []
    for sym in context_data.get("symbols") or []:
        start_line, end_line = _parse_symbol_lines(sym.get("lines"))
        rows.append(
            normalize_hit(
                {
                    "file_path": sym.get("file_path"),
                    "start_line": start_line,
                    "end_line": end_line,
                    "text": (
                        sym.get("code")
                        or sym.get("chunk_text")
                        or sym.get("body_snippet")
                        or sym.get("text")
                        or ""
                    ),
                    "chunk_text": sym.get("chunk_text") or sym.get("code") or "",
                    "preview": sym.get("summary") or "",
                    "authorized": True,
                }
            )
        )
    return rows


def _repair_prompt_for(report: Any) -> str:
    id_to_text = {c.claim_id: c.text for c in (getattr(report, "claims", None) or [])}
    lines = []
    for cid in (getattr(report, "unsupported_claims", None) or [])[:8]:
        text = (id_to_text.get(cid) or "").strip().replace("\n", " ")[:400]
        lines.append(f"- {cid}: {text}" if text else f"- {cid}")
    blob = "\n".join(lines) if lines else ", ".join(
        getattr(report, "unsupported_claims", None) or []
    )
    return (
        "Repair pass: keep only claims supported by the evidence below. "
        "Drop unsupported claims. Cite as path:start-end with a verbatim quote.\n"
        f"Unsupported claims:\n{blob}\n"
        "Rewrite the answer."
    )


def _post_prepack_max_rounds(did_prepack: bool) -> int:
    if not did_prepack:
        return _MAX_TOOL_ROUNDS
    return int(getattr(settings, "chat_post_prepack_max_tool_rounds", 8) or 8)


def _should_emit_checkpoint(*, did_prepack: bool, tool_rounds: int, prepack_base: int) -> bool:
    if not did_prepack:
        return True
    drill_rounds = tool_rounds - prepack_base
    return drill_rounds >= 2


def _missing_obligations(context_data: dict[str, Any] | None) -> bool:
    ans = (context_data or {}).get("answerability") or {}
    return bool(ans.get("uncovered_obligations") or ans.get("missing_entities"))


def _force_tool_use(
    context_data: dict[str, Any] | None, *, continuation: bool = False
) -> bool:
    """Require a tool call when distinctive tokens are still ungrounded.

    Continuation rounds use the same predicate so the loop can stop once
    bodies contain the query tokens, instead of always ``auto`` (early stop)
    or always ``required`` (stranded at max rounds).
    """
    from app.intelligence.subject_grounding import subject_grounded

    data = context_data or {}
    if _missing_obligations(data):
        return True
    if data.get("hop_pending"):
        return True
    query = str(data.get("query") or "")
    symbols = list(data.get("symbols") or [])
    if query and not subject_grounded(query, symbols):
        return True
    if not continuation and str(data.get("mode") or "") == "scaffold":
        return True
    return False


def _extract_canvas_task(text: str, fallback: str) -> str:
    match = re.search(r"(?im)^##\s+Task\s*\n+(.+?)(?=\n##\s|\Z)", text or "", re.S)
    if match:
        return " ".join(match.group(1).split())[:400]
    return (fallback or "").strip()[:400]


class ChatService:
    def __init__(
        self,
        *,
        conversations: ChatConversationRepository,
        messages: ChatMessageRepository,
        projects: ProjectRepository,
        assembler: ContextAssembler,
        db_session: Any = None,
    ) -> None:
        self._conversations = conversations
        self._messages = messages
        self._projects = projects
        self._assembler = assembler
        self._db = db_session

    async def create_conversation(
        self, user_id: UUID, *, project_id: UUID, mode: str = "chat"
    ) -> ChatConversation:
        if mode not in ("chat", "enhance"):
            raise ValidationError("mode must be 'chat' or 'enhance'")
        await self._require_project(user_id, project_id)
        return await self._conversations.add(
            ChatConversation(user_id=user_id, project_id=project_id, mode=mode)
        )

    async def list_conversations(
        self, user_id: UUID, *, project_id: UUID | None = None, mode: str | None = None
    ) -> list[ChatConversation]:
        return await self._conversations.list_for_user(user_id, project_id=project_id, mode=mode)

    async def get_conversation(
        self, user_id: UUID, conversation_id: UUID
    ) -> tuple[ChatConversation, list[ChatMessage]]:
        conversation = await self._require_conversation(user_id, conversation_id)
        msgs = await self._messages.list_for_conversation(conversation_id)
        return conversation, msgs

    async def rename_conversation(
        self, user_id: UUID, conversation_id: UUID, title: str
    ) -> ChatConversation:
        conversation = await self._require_conversation(user_id, conversation_id)
        return await self._conversations.rename(conversation, title)

    async def delete_conversation(self, user_id: UUID, conversation_id: UUID) -> None:
        conversation = await self._require_conversation(user_id, conversation_id)
        await self._conversations.delete(conversation)

    async def _require_conversation(
        self, user_id: UUID, conversation_id: UUID
    ) -> ChatConversation:
        conversation = await self._conversations.get_by_id_for_user(conversation_id, user_id)
        if conversation is None:
            raise NotFoundError("ChatConversation", str(conversation_id))
        return conversation

    async def _require_project(self, user_id: UUID, project_id: UUID):
        from app.core.access import require_project_access

        project = await self._projects.get_by_id(project_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))
        await require_project_access(user_id, project, self._projects.session)
        return project

    async def _active_overlay_id(self, user_id: UUID, parent_project_id: UUID):
        if self._db is None:
            return None
        from app.repositories.project_overlays_repository import ProjectOverlaysRepository

        ov = await ProjectOverlaysRepository(self._db).get_for_user(
            user_id, parent_project_id
        )
        if ov is not None and ov.status not in ("idle", "failed"):
            return ov.overlay_project_id
        return None

    async def _persist_assistant_turn(
        self, conversation: ChatConversation, text: str, context_data: dict[str, Any]
    ) -> None:
        await self._messages.add(
            ChatMessage(
                conversation_id=conversation.id,
                role="assistant",
                content=text,
                retrieved_context=context_data or None,
            )
        )
        await self._conversations.touch(conversation)

    async def _emit_work_tool(
        self,
        *,
        call_name: str,
        args: dict[str, Any],
        call_id: str,
        project: Any,
        user_id: UUID,
        context_data: dict[str, Any],
        result_box: dict[str, Any],
        seen_work_items: dict[str, dict[str, Any]],
        tool_rounds: int,
    ) -> AsyncIterator[dict[str, Any]]:
        """Shared Jira/Notion tool execution for chat and canvas loops.

        All three tools are deterministic within a turn (same key/query always
        returns the same snapshot), so every branch checks `seen_work_items`
        before doing real work and writes `result_box["cache_hit"] = True` on
        a repeat, so the caller can end the tool loop immediately instead of
        waiting for the generic stall-round counter.
        """
        tool_result = ""
        cache_hit = False
        if call_name == "get_work_item":
            work_key = (args.get("work_key") or "").strip()
            live = args.get("live", False)
            yield {
                "type": "tool-input-available",
                "toolCallId": call_id,
                "toolName": "get_work_item",
                "input": {"work_key": work_key, "live": live},
                "dynamic": True,
            }
            if not work_key:
                tool_result = "Error: work_key is required."
                yield {
                    "type": "tool-output-error",
                    "toolCallId": call_id,
                    "errorText": tool_result,
                    "dynamic": True,
                }
            else:
                cache_key = f"{work_key.lower()}|{bool(live)}"
                cached = seen_work_items.get(cache_key)
                if cached is not None and not live:
                    cache_hit = True
                    tool_result = _cached_tool_result(cached, "get_work_item", tool_rounds)
                    yield {
                        "type": "tool-output-available",
                        "toolCallId": call_id,
                        "output": {**cached["output"], "cached": True},
                        "dynamic": True,
                    }
                else:
                    yield _status("fetching work item" + (" (live)" if live else ""))
                    try:
                        recall = self._assembler._work_recall_factory(self._db)
                        snapshot = await recall.build_snapshot(
                            project.id,
                            user_id=str(user_id),
                            work_key=work_key,
                            live=live,
                        )
                        tool_result = format_work_snapshot(snapshot, mode="compact")
                        context_data.setdefault("work_items", []).append(
                            {
                                "work_key": snapshot.get("work_key"),
                                "title": snapshot.get("title"),
                                "status": snapshot.get("status"),
                                "url": snapshot.get("url"),
                                "provider": snapshot.get("provider"),
                            }
                        )
                        output = {
                            "work_key": snapshot.get("work_key"),
                            "title": snapshot.get("title"),
                            "status": snapshot.get("status"),
                            "provider": snapshot.get("provider"),
                        }
                        if not live:
                            seen_work_items[cache_key] = {
                                "result": tool_result,
                                "output": output,
                                "round": tool_rounds,
                            }
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": call_id,
                            "output": output,
                            "dynamic": True,
                        }
                    except AnchorAmbiguousError as exc:
                        candidates_text = "\n".join(
                            f"- {c['work_key']}: {c['title']}" for c in exc.candidates
                        )
                        tool_result = f"{exc.message}\n\nDid you mean:\n{candidates_text}"
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": call_id,
                            "output": {"ambiguous": True, "candidates": exc.candidates},
                            "dynamic": True,
                        }
                    except NotFoundError as exc:
                        tool_result = f"Work item '{work_key}' not found. {str(exc)}"
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": tool_result,
                            "dynamic": True,
                        }
                    except Exception as exc:
                        logger.warning("chat.get_work_item_failed", error=str(exc))
                        tool_result = f"Failed to fetch work item: {str(exc)}"
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": tool_result,
                            "dynamic": True,
                        }
        elif call_name == "search_work":
            search_query = (args.get("query") or "").strip()
            limit = args.get("limit", 5)
            yield {
                "type": "tool-input-available",
                "toolCallId": call_id,
                "toolName": "search_work",
                "input": {"query": search_query, "limit": limit},
                "dynamic": True,
            }
            if not search_query:
                tool_result = "Error: query is required."
                yield {
                    "type": "tool-output-error",
                    "toolCallId": call_id,
                    "errorText": tool_result,
                    "dynamic": True,
                }
            else:
                cache_key = f"search_work:{search_query.strip().lower()}"
                cached = seen_work_items.get(cache_key)
                if cached is not None:
                    cache_hit = True
                    tool_result = _cached_tool_result(cached, "search_work", tool_rounds)
                    yield {
                        "type": "tool-output-available",
                        "toolCallId": call_id,
                        "output": {**cached["output"], "cached": True},
                        "dynamic": True,
                    }
                else:
                    yield _status("searching work items")
                    try:
                        from app.work.recall.anchor import AnchorResolver

                        resolver = AnchorResolver(self._db)
                        entity, score, candidates = await resolver._resolve_from_message(
                            project.id,
                            search_query,
                            viewer_jira_account_id=None,
                            return_candidates=True,
                        )
                        results = []
                        for ent, sc in (candidates or [])[:limit]:
                            meta = ent.metadata_json or {}
                            results.append(
                                {
                                    "work_key": meta.get("issue_key") or ent.external_id,
                                    "title": ent.title,
                                    "status": ent.status,
                                    "provider": ent.provider,
                                    "score": sc,
                                }
                            )
                        if not results and entity is not None:
                            meta = entity.metadata_json or {}
                            results.append(
                                {
                                    "work_key": meta.get("issue_key") or entity.external_id,
                                    "title": entity.title,
                                    "status": entity.status,
                                    "provider": entity.provider,
                                    "score": score,
                                }
                            )
                        tool_result = format_work_search_results(results)
                        output = {
                            "query": search_query,
                            "result_count": len(results),
                            "top_result": results[0] if results else None,
                        }
                        seen_work_items[cache_key] = {
                            "result": tool_result,
                            "output": output,
                            "round": tool_rounds,
                        }
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": call_id,
                            "output": output,
                            "dynamic": True,
                        }
                    except Exception as exc:
                        logger.warning("chat.search_work_failed", error=str(exc))
                        tool_result = f"Failed to search work items: {str(exc)}"
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": tool_result,
                            "dynamic": True,
                        }
        else:
            work_key = (args.get("work_key") or "").strip()
            yield {
                "type": "tool-input-available",
                "toolCallId": call_id,
                "toolName": "inspect_context",
                "input": {"work_key": work_key},
                "dynamic": True,
            }
            if not work_key:
                tool_result = "Error: work_key is required."
                yield {
                    "type": "tool-output-error",
                    "toolCallId": call_id,
                    "errorText": tool_result,
                    "dynamic": True,
                }
            else:
                cache_key = f"inspect:{work_key.lower()}"
                cached = seen_work_items.get(cache_key)
                if cached is not None:
                    cache_hit = True
                    tool_result = _cached_tool_result(cached, "inspect_context", tool_rounds)
                    yield {
                        "type": "tool-output-available",
                        "toolCallId": call_id,
                        "output": {**cached["output"], "cached": True},
                        "dynamic": True,
                    }
                else:
                    yield _status("inspecting context")
                    try:
                        recall = self._assembler._work_recall_factory(self._db)
                        snapshot = await recall.build_snapshot(
                            project.id,
                            user_id=str(user_id),
                            work_key=work_key,
                        )
                        tool_result = format_work_snapshot(snapshot, mode="full")
                        context_data.setdefault("work_items", []).append(
                            {
                                "work_key": snapshot.get("work_key"),
                                "title": snapshot.get("title"),
                                "status": snapshot.get("status"),
                                "url": snapshot.get("url"),
                                "provider": snapshot.get("provider"),
                                "code_targets": snapshot.get("code_targets", []),
                            }
                        )
                        output = {
                            "work_key": snapshot.get("work_key"),
                            "title": snapshot.get("title"),
                            "provider": snapshot.get("provider"),
                            "requirements_count": len(snapshot.get("requirements", [])),
                            "code_files_count": len(snapshot.get("code_targets", [])),
                        }
                        seen_work_items[cache_key] = {
                            "result": tool_result,
                            "output": output,
                            "round": tool_rounds,
                        }
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": call_id,
                            "output": output,
                            "dynamic": True,
                        }
                    except NotFoundError as exc:
                        tool_result = f"Work item '{work_key}' not found. {str(exc)}"
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": tool_result,
                            "dynamic": True,
                        }
                    except Exception as exc:
                        logger.warning("chat.inspect_context_failed", error=str(exc))
                        tool_result = f"Failed to inspect context: {str(exc)}"
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": tool_result,
                            "dynamic": True,
                        }
        result_box["text"] = tool_result
        result_box["cache_hit"] = cache_hit

    async def _emit_list_files_tool(
        self,
        *,
        args: dict[str, Any],
        call_id: str,
        call_name: str,
        project: Any,
        user_id: UUID,
        overlay_pid: UUID | None,
        seen_listings: dict[str, dict[str, Any]],
        tool_rounds: int,
        result_box: dict[str, Any],
    ) -> AsyncIterator[dict[str, Any]]:
        """Shared list_files execution for chat and canvas loops.

        Prefers a live directory listing from a connected desktop Agent when
        one is paired; falls back to the index-based listing otherwise, or on
        any live error. ``result_box["cache_hit"]`` tells the caller whether
        to bump its round cache-hit counter.
        """
        tool_result = ""
        list_path = (args.get("path") or "").strip() or None
        list_pattern = (args.get("pattern") or "").strip() or None
        yield {
            "type": "tool-input-available",
            "toolCallId": call_id,
            "toolName": call_name,
            "input": {"path": list_path, "pattern": list_pattern},
            "dynamic": True,
        }
        await asyncio.sleep(0)

        listing_key = make_listing_cache_key(list_path, list_pattern)
        cached = seen_listings.get(listing_key)
        if cached is not None:
            result_box["cache_hit"] = True
            tool_result = _cached_tool_result(cached, "list_files", tool_rounds)
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": {**cached["output"], "cached": True},
                "dynamic": True,
            }
            await asyncio.sleep(0)
        else:
            source = "index"
            try:
                if await is_live_available(project, user_id=user_id, session=self._projects.session):
                    try:
                        listing = await live_list_files(
                            project,
                            path=list_path,
                            pattern=list_pattern,
                            user_id=user_id,
                            session=self._projects.session,
                        )
                        source = "agent"
                    except (AgentOfflineError, AgentRpcTimeoutError, AgentRpcError) as exc:
                        logger.info("chat.live_list_files_fallback", error=str(exc))
                        listing = self._assembler.list_files(
                            project.id,
                            path=list_path,
                            pattern=list_pattern,
                            overlay_project_id=overlay_pid,
                        )
                else:
                    listing = self._assembler.list_files(
                        project.id,
                        path=list_path,
                        pattern=list_pattern,
                        overlay_project_id=overlay_pid,
                    )
                tool_result = listing.render()
                listing_output = {**listing_summary(listing), "source": source}
                seen_listings[listing_key] = {
                    "result": tool_result,
                    "output": listing_output,
                    "round": tool_rounds,
                }
                yield {
                    "type": "tool-output-available",
                    "toolCallId": call_id,
                    "output": listing_output,
                    "dynamic": True,
                }
                await asyncio.sleep(0)
            except Exception as exc:
                logger.warning(
                    "chat.list_files_failed", error=str(exc), path=list_path, pattern=list_pattern
                )
                tool_result = (
                    "Listing the file index failed. Do NOT invent file "
                    "paths — use search_codebase, or say Prism could not "
                    "read the index."
                )
                yield {
                    "type": "tool-output-error",
                    "toolCallId": call_id,
                    "errorText": str(exc) or "Listing failed",
                    "dynamic": True,
                }
                await asyncio.sleep(0)
        result_box["text"] = tool_result

    async def _emit_read_file_tool(
        self,
        *,
        args: dict[str, Any],
        call_id: str,
        call_name: str,
        project: Any,
        user_id: UUID,
        overlay_pid: UUID | None,
        seen_reads: dict[str, dict[str, Any]],
        tool_rounds: int,
        context_data: dict[str, Any],
        reading_status: str,
        emit_grounding_status: bool = False,
        result_box: dict[str, Any],
    ) -> AsyncIterator[dict[str, Any]]:
        """Shared read_file execution for chat and canvas loops.

        Prefers a live read from a connected desktop Agent when one is
        paired; falls back to the index-based read otherwise, or on any live
        error. ``result_box["cache_hit"]`` tells the caller whether to bump
        its round cache-hit counter.
        """
        tool_result = ""
        read_path = (args.get("path") or "").strip()
        read_symbol = (args.get("symbol") or "").strip() or None
        read_start = _as_line_number(args.get("start_line"))
        read_end = _as_line_number(args.get("end_line"))
        yield {
            "type": "tool-input-available",
            "toolCallId": call_id,
            "toolName": call_name,
            "input": {
                "path": read_path,
                "symbol": read_symbol,
                "start_line": read_start,
                "end_line": read_end,
            },
            "dynamic": True,
        }
        await asyncio.sleep(0)

        if not read_path:
            tool_result = "Error: path is required. Use list_files to find the path first."
            yield {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": tool_result,
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
            return

        read_key = make_read_cache_key(read_path, read_symbol, read_start, read_end)
        cached = seen_reads.get(read_key)
        if cached is not None:
            result_box["cache_hit"] = True
            tool_result = _cached_tool_result(cached, "read_file", tool_rounds)
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": {**cached["output"], "cached": True},
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
            return

        yield _status(reading_status)
        await asyncio.sleep(0)
        source = "index"
        try:
            if await is_live_available(project, user_id=user_id, session=self._projects.session):
                try:
                    read_result = await live_read_file(
                        project,
                        path=read_path,
                        symbol=read_symbol,
                        start_line=read_start,
                        end_line=read_end,
                        user_id=user_id,
                        session=self._projects.session,
                    )
                    source = "agent"
                except (AgentOfflineError, AgentRpcTimeoutError, AgentRpcError) as exc:
                    logger.info("chat.live_read_file_fallback", error=str(exc))
                    read_result = self._assembler.read_file(
                        project.id,
                        path=read_path,
                        symbol=read_symbol,
                        start_line=read_start,
                        end_line=read_end,
                        overlay_project_id=overlay_pid,
                    )
            else:
                read_result = self._assembler.read_file(
                    project.id,
                    path=read_path,
                    symbol=read_symbol,
                    start_line=read_start,
                    end_line=read_end,
                    overlay_project_id=overlay_pid,
                )
            tool_result = read_result.render()
            cited = _absorb_read_evidence(
                context_data, read_evidence_symbols(read_result), project.name
            )
            read_output = {**read_summary(read_result), "source": source, "cited_spans": cited}
            seen_reads[read_key] = {
                "result": tool_result,
                "output": read_output,
                "round": tool_rounds,
            }
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": read_output,
                "dynamic": True,
            }
            await asyncio.sleep(0)
            if cited and emit_grounding_status:
                yield _status("grounding", sources=len(context_data.get("symbols") or []))
                await asyncio.sleep(0)
        except Exception as exc:
            logger.warning("chat.read_file_failed", error=str(exc), path=read_path)
            tool_result = (
                "Reading that file failed. Do NOT invent its "
                "contents — use search_codebase, or say Prism "
                "could not read the file."
            )
            yield {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": str(exc) or "Read failed",
                "dynamic": True,
            }
            await asyncio.sleep(0)
        result_box["text"] = tool_result

    async def _emit_grep_tool(
        self,
        *,
        args: dict[str, Any],
        call_id: str,
        call_name: str,
        project: Any,
        user_id: UUID,
        overlay_pid: UUID | None,
        seen_greps: dict[str, dict[str, Any]],
        tool_rounds: int,
        result_box: dict[str, Any],
    ) -> AsyncIterator[dict[str, Any]]:
        """Shared grep_files execution for chat and canvas loops.

        Prefers a live regex search over a connected desktop Agent's real disk
        when one is paired; falls back to a regex scan over indexed chunk
        content otherwise, or on any live error. ``result_box["cache_hit"]``
        tells the caller whether to bump its round cache-hit counter.
        """
        tool_result = ""
        grep_pattern = (args.get("pattern") or "").strip()
        grep_path = (args.get("path") or "").strip() or None
        case_sensitive = args.get("case_sensitive")
        case_sensitive = True if case_sensitive is None else bool(case_sensitive)
        yield {
            "type": "tool-input-available",
            "toolCallId": call_id,
            "toolName": call_name,
            "input": {"pattern": grep_pattern, "path": grep_path, "case_sensitive": case_sensitive},
            "dynamic": True,
        }
        await asyncio.sleep(0)

        if not grep_pattern:
            tool_result = "Error: pattern is required."
            yield {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": tool_result,
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
            return

        grep_key = make_grep_cache_key(grep_pattern, grep_path, case_sensitive)
        cached = seen_greps.get(grep_key)
        if cached is not None:
            result_box["cache_hit"] = True
            tool_result = _cached_tool_result(cached, "grep_files", tool_rounds)
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": {**cached["output"], "cached": True},
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
            return

        source = "index"
        try:
            if await is_live_available(project, user_id=user_id, session=self._projects.session):
                try:
                    grep_result = await live_grep_files(
                        project,
                        pattern=grep_pattern,
                        path=grep_path,
                        case_sensitive=case_sensitive,
                        user_id=user_id,
                        session=self._projects.session,
                    )
                    source = "agent"
                except (AgentOfflineError, AgentRpcTimeoutError, AgentRpcError) as exc:
                    logger.info("chat.live_grep_fallback", error=str(exc))
                    grep_result = self._assembler.grep_files(
                        project.id,
                        pattern=grep_pattern,
                        path=grep_path,
                        case_sensitive=case_sensitive,
                        overlay_project_id=overlay_pid,
                    )
            else:
                grep_result = self._assembler.grep_files(
                    project.id,
                    pattern=grep_pattern,
                    path=grep_path,
                    case_sensitive=case_sensitive,
                    overlay_project_id=overlay_pid,
                )
            tool_result = grep_result.render()
            grep_output = {**grep_summary(grep_result), "source": source}
            seen_greps[grep_key] = {
                "result": tool_result,
                "output": grep_output,
                "round": tool_rounds,
            }
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": grep_output,
                "dynamic": True,
            }
            await asyncio.sleep(0)
        except Exception as exc:
            logger.warning(
                "chat.grep_failed", error=str(exc), pattern=grep_pattern, path=grep_path
            )
            tool_result = (
                "Searching file contents failed. Do NOT invent matches — use "
                "search_codebase, or say Prism could not search the project."
            )
            yield {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": str(exc) or "Grep failed",
                "dynamic": True,
            }
            await asyncio.sleep(0)
        result_box["text"] = tool_result

    async def _emit_query_metrics_tool(
        self,
        *,
        args: dict[str, Any],
        call_id: str,
        project: Any,
        user_id: UUID,
        user_text: str,
        context_data: dict[str, Any],
        seen_metrics: dict[str, dict[str, Any]],
        tool_rounds: int,
        result_box: dict[str, Any],
    ) -> AsyncIterator[dict[str, Any]]:
        """Run live Grafana/Prometheus for chat (first-class metrics path)."""
        metrics_query = (args.get("query") or "").strip() or user_text
        promql = (args.get("promql") or "").strip() or None
        cache_key = f"{metrics_query.lower()}::{promql or ''}"
        yield {
            "type": "tool-input-available",
            "toolCallId": call_id,
            "toolName": "query_metrics",
            "input": {"query": metrics_query, "promql": promql},
            "dynamic": True,
        }
        await asyncio.sleep(0)

        cached = seen_metrics.get(cache_key)
        if cached is not None:
            result_box["cache_hit"] = True
            tool_result = _cached_tool_result(cached, "query_metrics", tool_rounds)
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": {**cached["output"], "cached": True},
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
            return

        yield _status("querying metrics")
        await asyncio.sleep(0)
        try:
            from app.repositories.oauth_connection_repository import (
                OAuthConnectionRepository,
            )
            from app.services.grafana_service import GrafanaService

            if self._db is None:
                raise ValidationError("Database session required for metrics")
            grafana = GrafanaService(OAuthConnectionRepository(self._db))
            bundle = await grafana.query_metrics_for_project(
                self._db,
                user_id=user_id,
                project_id=project.id,
                query=metrics_query,
                promql=promql,
            )
            live_ok = bool(bundle.get("live_metrics")) and not bundle.get("live_error")
            status = (
                "live_metrics"
                if live_ok
                else (
                    "alerts_only"
                    if bundle.get("alerts")
                    else ("not_connected" if bundle.get("live_error") else "empty")
                )
            )
            metrics_payload = {**bundle, "status": status}
            round_context = {
                "project_name": project.name,
                "pack": {"metrics": metrics_payload},
                "retrieval_trace": {"metrics": metrics_payload},
                "symbols": [],
                "warnings": [],
                "log_events": [],
            }
            context_block = format_context_block(round_context)
            tool_result = (
                context_block
                or bundle.get("live_error")
                or "No live metrics or Grafana alerts found."
            )
            merged = _merge_retrieved_context(context_data, round_context)
            context_data.clear()
            context_data.update(merged)

            output = {
                "query": metrics_query,
                "status": status,
                "series_count": len(bundle.get("live_metrics") or []),
                "alert_count": len(bundle.get("alerts") or []),
                "datasource_uid": bundle.get("datasource_uid"),
            }
            seen_metrics[cache_key] = {
                "result": tool_result,
                "output": output,
                "round": tool_rounds,
            }
            yield {
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": output,
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result
        except Exception as exc:
            logger.warning("chat.query_metrics_failed", error=str(exc))
            tool_result = (
                f"Metrics query failed: {exc}. Say so rather than inventing series. "
                "If Grafana is webhook-only, ask the user to connect a Prometheus datasource."
            )
            yield {
                "type": "tool-output-error",
                "toolCallId": call_id,
                "errorText": str(exc) or "Metrics query failed",
                "dynamic": True,
            }
            await asyncio.sleep(0)
            result_box["text"] = tool_result

    async def _generate_title(self, text: str, *, fallback: str) -> str:
        gateway = get_llm_gateway()
        if not gateway.is_configured():
            return fallback
        try:
            with usage_scope(operation=OP_CHAT_TITLE):
                raw = await gateway.complete(_TITLE_PROMPT.format(text=text[:2000]))
        except Exception as exc:
            logger.warning("chat.title_generation_failed", error=str(exc))
            return fallback
        title = (raw or "").strip().strip('"').strip("'").strip()
        return title[:_TITLE_MAX] if title else fallback

    async def stream_reply(
        self, user_id: UUID, conversation_id: UUID, user_text: str
    ) -> AsyncIterator[dict[str, Any]]:
        conversation = await self._require_conversation(user_id, conversation_id)
        project = await self._require_project(user_id, conversation.project_id)
        overlay_pid = await self._active_overlay_id(user_id, project.id)
        # Not usage_scope(): this is an async generator, so a scope spanning a
        # yield would reset inside the caller's context. The request task owns
        # this context and discards it when the turn ends.
        set_usage_context(
            user_id=str(user_id),
            project_id=str(project.id),
            conversation_id=str(conversation_id),
        )

        prior = await self._messages.list_for_conversation(conversation_id)

        # Parse pins from first message if this is the start of conversation
        if not prior and user_text:
            pins, cleaned_text = extract_pins(user_text)
            if pins:
                conversation.pinned_work_keys = {
                    "pins": [{"type": p.type, "value": p.value, "display": p.display} for p in pins]
                }
                await self._conversations.touch(conversation)
                # Use cleaned text for the rest of the flow
                user_text = cleaned_text or user_text

        # Add work tools if work recall factory is available
        tools = [
            _SEARCH_TOOL,
            _LIST_FILES_TOOL,
            _READ_FILE_TOOL,
            _GREP_TOOL,
            _QUERY_METRICS_TOOL,
        ]
        work_tools_available = (
            self._assembler._work_recall_factory is not None and self._db is not None
        )
        if work_tools_available:
            tools.extend([_GET_WORK_TOOL, _SEARCH_WORK_TOOL, _INSPECT_CONTEXT_TOOL])
        
        try:
            overview = self._assembler.project_overview(
                project.id, overlay_project_id=overlay_pid
            )
        except Exception as exc:
            logger.warning("chat.project_overview_failed", error=str(exc))
            overview = {"total_files": 0}
        project_preamble = _build_project_preamble(
            project.name, overview, work_tools_available=work_tools_available
        )
        system_prompt = f"{_TOOL_SYSTEM_PROMPT}\n\n{project_preamble}"
        if conversation.mode == "enhance" and conversation.canvas_content:
            tools.append(_CANVAS_EDIT_TOOL)
            system_prompt = (
                f"{_TOOL_SYSTEM_PROMPT}\n\n{project_preamble}\n\nThe user is reviewing this "
                f"generated prompt (the 'canvas'):\n\n{conversation.canvas_content}\n\n"
                "The canvas text is a draft, not retrieved evidence — do not cite it as code.\n\n"
                "Three kinds of messages, handled differently:\n"
                "1. MECHANICAL EDIT — translate, shorten, reformat, fix wording, reorder, or "
                "any change using text you already have. No search needed: call "
                "propose_canvas_edit directly, quoting the exact text to replace.\n"
                "2. GROUNDED EDIT REQUEST — 'add more context', 'enhance/expand this point', "
                "'fill in missing details', or anything explicitly asking you to change the "
                "canvas using facts not already in it. Call search_codebase FIRST to find the "
                "real code/usage/callers behind that part, THEN call propose_canvas_edit using "
                "what you found. Do not invent plausible-sounding detail — an elaboration not "
                "grounded in retrieved evidence is worse than no elaboration.\n"
                "3. PLAIN QUESTION — the user just asks something ('what's the pattern for X', "
                "'why is Y needed'), with no explicit edit instruction. Search and answer it "
                "normally in chat. BUT: if your answer resolves — fully or partially — an item "
                "listed under the canvas's '## Open Questions' section (or fills a gap the "
                "canvas flagged elsewhere as unspecified/assumed), you MUST ALSO call "
                "propose_canvas_edit in that same turn to fold the resolved answer into the "
                "canvas (e.g. replacing the relevant Open Questions bullet, or removing it if "
                "nothing about it remains open) — do not leave the canvas stating a question is "
                "open once you and the user both know the answer. A plain question that doesn't "
                "touch anything the canvas flagged as open or missing needs no edit.\n"
                "If several spots need changing, include all of them as separate entries in "
                "one propose_canvas_edit call instead of calling it multiple times. The user "
                "must approve before anything applies."
            )
        chat_messages_payload: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in _select_history(prior):
            chat_messages_payload.append({"role": m.role, "content": m.content})
        ledger = compact_ledger_message(prior)
        if ledger:
            chat_messages_payload.append(ledger)
        chat_messages_payload.append({"role": "user", "content": user_text})
        mode = conversation.mode or "chat"
        task_kind = classify_task_kind(
            user_text, mode=mode, canvas_content=conversation.canvas_content
        )
        pin_key = pinned_work_key_from_conversation(conversation)
        prefer_scaffold = prefer_scaffold_for_kind(task_kind, mode=mode)
        did_prepack = False
        assemble_failed = False
        skip_drill = False
        content_spans = 0
        prepack_base = 0

        await self._messages.add(
            ChatMessage(conversation_id=conversation_id, role="user", content=user_text)
        )
        title_task: asyncio.Task[str] | None = None
        if not conversation.title:
            title_task = asyncio.create_task(
                self._generate_title(
                    user_text, fallback=user_text.strip()[:_TITLE_MAX] or "New chat"
                )
            )
        titles = _TitleEmitter(conversation, title_task)

        message_id = f"msg_{uuid.uuid4().hex}"
        yield {"type": "start", "messageId": message_id}
        await asyncio.sleep(0)

        gateway = get_llm_gateway()
        full_text_parts: list[str] = []
        context_data: dict[str, Any] = {}

        if not gateway.is_configured():
            yield {"type": "start-step"}
            yield {"type": "text-start", "id": message_id}
            fallback = (
                "No LLM is configured on the server "
                "(llm_model / llm_service_account_file / llm_gcp_project)."
            )
            full_text_parts.append(fallback)
            yield {"type": "text-delta", "id": message_id, "delta": fallback}
            yield {"type": "text-end", "id": message_id}
            yield {"type": "finish-step"}
            await asyncio.sleep(0)
        else:
            try:
                tool_rounds = 0
                stalled_rounds = 0
                checkpoint_msg: dict[str, Any] | None = None
                seen_search_queries: dict[str, dict[str, Any]] = {}
                seen_listings: dict[str, dict[str, Any]] = {}
                seen_reads: dict[str, dict[str, Any]] = {}
                seen_greps: dict[str, dict[str, Any]] = {}
                seen_metrics: dict[str, dict[str, Any]] = {}
                seen_work_items: dict[str, dict[str, Any]] = {}
                context_data["task_kind"] = task_kind
                context_data.setdefault("query", user_text)
                max_tool_rounds = tool_rounds + _post_prepack_max_rounds(did_prepack)
                decision = None
                if not skip_drill:
                    yield _status("thinking")
                    await asyncio.sleep(0)
                    decision = _coerce_tool_decision(
                        await gateway.chat_with_tools(
                            chat_messages_payload,
                            tools=tools,
                            tool_choice=(
                                "required" if _force_tool_use(context_data) else "auto"
                            ),
                        )
                    )

                while (
                    decision
                    and (decision.get("tool_calls") or [])
                    and tool_rounds < max_tool_rounds
                ):
                    tool_rounds += 1
                    round_calls = 0
                    round_cache_hits = 0
                    round_assistant_calls: list[dict] = []
                    round_tool_msgs: list[dict] = []
                    for call in list(decision.get("tool_calls") or []):
                        round_calls += 1
                        call_id = call["id"]
                        call_name = call["name"]
                        try:
                            args = json.loads(call.get("arguments") or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        logger.info(
                            "chat.tool_dispatch",
                            tool=call_name,
                            round=tool_rounds,
                            args=args,
                        )

                        yield {"type": "start-step"}
                        await asyncio.sleep(0)
                        yield {
                            "type": "tool-input-start",
                            "toolCallId": call_id,
                            "toolName": call_name,
                            "dynamic": True,
                        }
                        await asyncio.sleep(0)

                        if call_name == "propose_canvas_edit":
                            edits_raw = args.get("edits")
                            edits = edits_raw if isinstance(edits_raw, list) else []
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": call_name,
                                "input": {"edits": edits},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)

                            error = _validate_canvas_edits(conversation.canvas_content or "", edits)
                            if error is None:
                                from app.intelligence.canvas_verifier import (
                                    apply_canvas_edits,
                                    listing_dirs_from_context,
                                    strip_canvas,
                                    verify_canvas,
                                )

                                preview = apply_canvas_edits(
                                    conversation.canvas_content or "", edits
                                )
                                canvas_kind = context_data.get("task_kind") or task_kind
                                canvas_report = verify_canvas(
                                    text=preview,
                                    task_kind=canvas_kind,
                                    symbols=context_data.get("symbols") or [],
                                    listing_dirs=listing_dirs_from_context(context_data),
                                    seam_paths=list(context_data.get("seam_paths") or []),
                                    query=user_text,
                                )
                                if not canvas_report.ok:
                                    stripped = strip_canvas(
                                        preview,
                                        _extract_canvas_task(preview, user_text),
                                        canvas_report.violations,
                                    )
                                    edits = [
                                        {
                                            "find": conversation.canvas_content or "",
                                            "replace": stripped,
                                            "label": "stripped_after_verify",
                                        }
                                    ]
                                    context_data["canvas_stripped"] = True
                                context_data["canvas_verification"] = canvas_report.to_dict()
                                yield {"type": "finish-step"}
                                await asyncio.sleep(0)
                                pending_text = decision.get("content")
                                if pending_text:
                                    yield _status("streaming")
                                    yield {"type": "start-step"}
                                    yield {"type": "text-start", "id": message_id}
                                    full_text_parts.append(pending_text)
                                    yield {
                                        "type": "text-delta",
                                        "id": message_id,
                                        "delta": pending_text,
                                    }
                                    yield {"type": "text-end", "id": message_id}
                                    yield {"type": "finish-step"}
                                    await asyncio.sleep(0)
                                assistant_text = "".join(full_text_parts) or (
                                    f"Proposed {len(edits)} edit"
                                    f"{'s' if len(edits) != 1 else ''} to the canvas."
                                )
                                persisted_context = dict(context_data)
                                persisted_context["canvas_edits"] = edits
                                title_part = await titles.resolve()
                                if title_part:
                                    yield title_part
                                    await asyncio.sleep(0)
                                await self._persist_assistant_turn(
                                    conversation, assistant_text, persisted_context
                                )
                                if context_data:
                                    yield {"type": "data-context", "data": context_data}
                                yield {
                                    "type": "message-metadata",
                                    "messageMetadata": {"createdAt": datetime.now(UTC).isoformat()},
                                }
                                yield {"type": "finish"}
                                return
                            tool_result = error
                            yield {
                                "type": "tool-output-error",
                                "toolCallId": call_id,
                                "errorText": error,
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)
                        elif call_name == "get_work_item":
                            work_key = (args.get("work_key") or "").strip()
                            live = args.get("live", False)
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": "get_work_item",
                                "input": {"work_key": work_key, "live": live},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)
                        
                            if not work_key:
                                tool_result = "Error: work_key is required."
                                yield {
                                    "type": "tool-output-error",
                                    "toolCallId": call_id,
                                    "errorText": tool_result,
                                    "dynamic": True,
                                }
                            else:
                                cache_key = f"{work_key.lower()}|{bool(live)}"
                                cached_work_item = seen_work_items.get(cache_key)
                                if cached_work_item is not None and not live:
                                    round_cache_hits += 1
                                    tool_result = _cached_tool_result(
                                        cached_work_item, "get_work_item", tool_rounds
                                    )
                                    yield {
                                        "type": "tool-output-available",
                                        "toolCallId": call_id,
                                        "output": {**cached_work_item["output"], "cached": True},
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                                else:
                                    yield _status("fetching work item" + (" (live)" if live else ""))
                                    await asyncio.sleep(0)
                                    try:
                                        recall = self._assembler._work_recall_factory(self._db)
                                        snapshot = await recall.build_snapshot(
                                            project.id,
                                            user_id=str(user_id),
                                            work_key=work_key,
                                            live=live,
                                        )
                                        tool_result = format_work_snapshot(snapshot, mode="compact")

                                        # Store work item in context for citations
                                        work_item_data = {
                                            "work_key": snapshot.get("work_key"),
                                            "title": snapshot.get("title"),
                                            "status": snapshot.get("status"),
                                            "url": snapshot.get("url"),
                                            "provider": snapshot.get("provider"),
                                        }
                                        context_data.setdefault("work_items", []).append(work_item_data)

                                        output = {
                                            "work_key": snapshot.get("work_key"),
                                            "title": snapshot.get("title"),
                                            "status": snapshot.get("status"),
                                            "provider": snapshot.get("provider"),
                                        }
                                        if not live:
                                            seen_work_items[cache_key] = {
                                                "result": tool_result,
                                                "output": output,
                                                "round": tool_rounds,
                                            }
                                        yield {
                                            "type": "tool-output-available",
                                            "toolCallId": call_id,
                                            "output": output,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except AnchorAmbiguousError as exc:
                                        # Multiple matches - ask user to clarify
                                        candidates_text = "\n".join(
                                            f"- {c['work_key']}: {c['title']}" for c in exc.candidates
                                        )
                                        tool_result = f"{exc.message}\n\nDid you mean:\n{candidates_text}"
                                        yield {
                                            "type": "tool-output-available",
                                            "toolCallId": call_id,
                                            "output": {
                                                "ambiguous": True,
                                                "candidates": exc.candidates,
                                            },
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except NotFoundError as exc:
                                        tool_result = f"Work item '{work_key}' not found. {str(exc)}"
                                        yield {
                                            "type": "tool-output-error",
                                            "toolCallId": call_id,
                                            "errorText": tool_result,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except Exception as exc:
                                        logger.warning("chat.get_work_item_failed", error=str(exc))
                                        tool_result = f"Failed to fetch work item: {str(exc)}"
                                        yield {
                                            "type": "tool-output-error",
                                            "toolCallId": call_id,
                                            "errorText": tool_result,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                        elif call_name == "search_work":
                            search_query = (args.get("query") or "").strip()
                            limit = args.get("limit", 5)
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": "search_work",
                                "input": {"query": search_query, "limit": limit},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)
                        
                            if not search_query:
                                tool_result = "Error: query is required."
                                yield {
                                    "type": "tool-output-error",
                                    "toolCallId": call_id,
                                    "errorText": tool_result,
                                    "dynamic": True,
                                }
                            else:
                                search_cache_key = f"search_work:{search_query.strip().lower()}"
                                cached_search_work = seen_work_items.get(search_cache_key)
                                if cached_search_work is not None:
                                    round_cache_hits += 1
                                    tool_result = _cached_tool_result(
                                        cached_search_work, "search_work", tool_rounds
                                    )
                                    yield {
                                        "type": "tool-output-available",
                                        "toolCallId": call_id,
                                        "output": {**cached_search_work["output"], "cached": True},
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                                else:
                                    yield _status("searching work items")
                                    await asyncio.sleep(0)
                                    try:
                                        recall = self._assembler._work_recall_factory(self._db)
                                        # Resolve via message search; collect top candidates
                                        from app.work.recall.anchor import AnchorResolver

                                        resolver = AnchorResolver(self._db)
                                        entity, score, candidates = await resolver._resolve_from_message(
                                            project.id,
                                            search_query,
                                            viewer_jira_account_id=None,
                                            return_candidates=True,
                                        )
                                        results = []
                                        for ent, sc in (candidates or [])[:limit]:
                                            meta = ent.metadata_json or {}
                                            results.append({
                                                "work_key": meta.get("issue_key") or ent.external_id,
                                                "title": ent.title,
                                                "status": ent.status,
                                                "provider": ent.provider,
                                                "score": sc,
                                            })
                                        if not results and entity is not None:
                                            meta = entity.metadata_json or {}
                                            results.append({
                                                "work_key": meta.get("issue_key") or entity.external_id,
                                                "title": entity.title,
                                                "status": entity.status,
                                                "provider": entity.provider,
                                                "score": score,
                                            })

                                        tool_result = format_work_search_results(results)

                                        search_output = {
                                            "query": search_query,
                                            "result_count": len(results),
                                            "top_result": results[0] if results else None,
                                        }
                                        seen_work_items[search_cache_key] = {
                                            "result": tool_result,
                                            "output": search_output,
                                            "round": tool_rounds,
                                        }
                                        yield {
                                            "type": "tool-output-available",
                                            "toolCallId": call_id,
                                            "output": search_output,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except Exception as exc:
                                        logger.warning("chat.search_work_failed", error=str(exc))
                                        tool_result = f"Failed to search work items: {str(exc)}"
                                        yield {
                                            "type": "tool-output-error",
                                            "toolCallId": call_id,
                                            "errorText": tool_result,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                        elif call_name == "inspect_context":
                            work_key = (args.get("work_key") or "").strip()
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": "inspect_context",
                                "input": {"work_key": work_key},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)
                        
                            if not work_key:
                                tool_result = "Error: work_key is required."
                                yield {
                                    "type": "tool-output-error",
                                    "toolCallId": call_id,
                                    "errorText": tool_result,
                                    "dynamic": True,
                                }
                            else:
                                inspect_cache_key = f"inspect:{work_key.lower()}"
                                cached_inspect = seen_work_items.get(inspect_cache_key)
                                if cached_inspect is not None:
                                    round_cache_hits += 1
                                    tool_result = _cached_tool_result(
                                        cached_inspect, "inspect_context", tool_rounds
                                    )
                                    yield {
                                        "type": "tool-output-available",
                                        "toolCallId": call_id,
                                        "output": {**cached_inspect["output"], "cached": True},
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                                else:
                                    yield _status("inspecting context")
                                    await asyncio.sleep(0)
                                    try:
                                        recall = self._assembler._work_recall_factory(self._db)
                                        snapshot = await recall.build_snapshot(
                                            project.id,
                                            user_id=str(user_id),
                                            work_key=work_key,
                                        )
                                        tool_result = format_work_snapshot(snapshot, mode="full")

                                        work_item_data = {
                                            "work_key": snapshot.get("work_key"),
                                            "title": snapshot.get("title"),
                                            "status": snapshot.get("status"),
                                            "url": snapshot.get("url"),
                                            "provider": snapshot.get("provider"),
                                            "code_targets": snapshot.get("code_targets", []),
                                        }
                                        context_data.setdefault("work_items", []).append(work_item_data)

                                        inspect_output = {
                                            "work_key": snapshot.get("work_key"),
                                            "title": snapshot.get("title"),
                                            "provider": snapshot.get("provider"),
                                            "requirements_count": len(snapshot.get("requirements", [])),
                                            "code_files_count": len(snapshot.get("code_targets", [])),
                                        }
                                        seen_work_items[inspect_cache_key] = {
                                            "result": tool_result,
                                            "output": inspect_output,
                                            "round": tool_rounds,
                                        }
                                        yield {
                                            "type": "tool-output-available",
                                            "toolCallId": call_id,
                                            "output": inspect_output,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except NotFoundError as exc:
                                        tool_result = f"Work item '{work_key}' not found. {str(exc)}"
                                        yield {
                                            "type": "tool-output-error",
                                            "toolCallId": call_id,
                                            "errorText": tool_result,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                                    except Exception as exc:
                                        logger.warning("chat.inspect_context_failed", error=str(exc))
                                        tool_result = f"Failed to inspect context: {str(exc)}"
                                        yield {
                                            "type": "tool-output-error",
                                            "toolCallId": call_id,
                                            "errorText": tool_result,
                                            "dynamic": True,
                                        }
                                        await asyncio.sleep(0)
                        elif call_name == "query_metrics":
                            metrics_box: dict[str, Any] = {"cache_hit": False, "text": ""}
                            async for event in self._emit_query_metrics_tool(
                                args=args,
                                call_id=call_id,
                                project=project,
                                user_id=user_id,
                                user_text=user_text,
                                context_data=context_data,
                                seen_metrics=seen_metrics,
                                tool_rounds=tool_rounds,
                                result_box=metrics_box,
                            ):
                                yield event
                            if metrics_box.get("cache_hit"):
                                round_cache_hits += 1
                            tool_result = metrics_box.get("text") or ""
                        elif call_name == "search_codebase":
                            search_query = (args.get("query") or "").strip() or user_text
                            search_query = _merge_user_constraints_into_query(user_text, search_query)
                            about_project_setup = args.get("about_project_setup")
                            if not isinstance(about_project_setup, bool):
                                about_project_setup = None
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": "search_codebase",
                                "input": {"query": search_query},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)

                            normalized_query = search_query.strip().lower()
                            cached = seen_search_queries.get(normalized_query)
                            if cached is not None:
                                round_cache_hits += 1
                                tool_result = _cached_tool_result(
                                    cached, "search_codebase", tool_rounds
                                )
                                yield {
                                    "type": "tool-output-available",
                                    "toolCallId": call_id,
                                    "output": {**cached["output"], "cached": True},
                                    "dynamic": True,
                                }
                                await asyncio.sleep(0)
                            else:
                                yield _status("searching")
                                await asyncio.sleep(0)
                                try:
                                    assembled = await self._assembler.assemble(
                                        user_id=user_id,
                                        project_id=project.id,
                                        query=search_query,
                                        db_session=self._db,
                                        limit=_TOOL_SEARCH_LIMIT,
                                        self_correct=True,
                                        about_project_setup=bool(about_project_setup)
                                        or looks_like_stack_setup(search_query),
                                        overlay_project_id=overlay_pid,
                                        prefer_scaffold=prefer_scaffold,
                                        pinned_work_key=pin_key,
                                        include_memory=False,
                                        auto_read=True,
                                        event_query=user_text,
                                    )
                                    round_context = assembled.to_retrieved_context()
                                    round_context["project_name"] = project.name
                                    context_block = format_context_block(round_context)
                                    if len(context_block) > _CHAT_CONTEXT_BLOCK_MAX_CHARS:
                                        context_block = (
                                            context_block[:_CHAT_CONTEXT_BLOCK_MAX_CHARS]
                                            + "\n... (truncated)\n[/Prism context]"
                                        )
                                    tool_result = (
                                        context_block
                                        or "No relevant evidence found in the codebase."
                                    )
                                    if (
                                        conversation.mode == "enhance"
                                        and conversation.canvas_content
                                        and "## Open Questions" in conversation.canvas_content
                                    ):
                                        tool_result += (
                                            "\n\n[Reminder: the canvas has an '## Open Questions' "
                                            "section. If the evidence above answers or narrows any "
                                            "item listed there, you MUST call propose_canvas_edit "
                                            "now — in this same round, before replying in chat — to "
                                            "fold the answer into the canvas (replace or remove that "
                                            "bullet). Do not leave a resolved question marked open.]"
                                        )
                                    context_data = _merge_retrieved_context(
                                        context_data, round_context
                                    )

                                    symbols = round_context.get("symbols") or []
                                    files = list(
                                        dict.fromkeys(
                                            s.get("file_path")
                                            for s in symbols
                                            if s.get("file_path")
                                        )
                                    )[:5]
                                    search_output = {
                                        "query": search_query,
                                        "confidence": round_context.get("confidence"),
                                        "result_count": len(symbols),
                                        "files": files,
                                    }
                                    seen_search_queries[normalized_query] = {
                                        "result": tool_result,
                                        "output": search_output,
                                        "round": tool_rounds,
                                    }
                                    yield {
                                        "type": "tool-output-available",
                                        "toolCallId": call_id,
                                        "output": search_output,
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                                except Exception as exc:
                                    logger.warning(
                                        "chat.context_retrieval_failed",
                                        error=str(exc),
                                        round=tool_rounds,
                                    )
                                    tool_result = (
                                        "Search failed or is temporarily unavailable. "
                                        "Do NOT invent file paths, APIs, or code behavior. "
                                        "Say that Prism could not retrieve codebase evidence "
                                        "and ask the user to retry after indexing/search recovers."
                                    )
                                    yield {
                                        "type": "tool-output-error",
                                        "toolCallId": call_id,
                                        "errorText": str(exc) or "Search failed",
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                        elif call_name in {"list_files", "read_file", "grep_files"}:
                            result_box: dict[str, Any] = {"text": ""}
                            if call_name == "list_files":
                                emitter = self._emit_list_files_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_listings=seen_listings,
                                    tool_rounds=tool_rounds,
                                    result_box=result_box,
                                )
                            elif call_name == "grep_files":
                                emitter = self._emit_grep_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_greps=seen_greps,
                                    tool_rounds=tool_rounds,
                                    result_box=result_box,
                                )
                            else:
                                emitter = self._emit_read_file_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_reads=seen_reads,
                                    tool_rounds=tool_rounds,
                                    context_data=context_data,
                                    reading_status="reading file",
                                    result_box=result_box,
                                )
                            async for event in emitter:
                                yield event
                                await asyncio.sleep(0)
                            if result_box.get("cache_hit"):
                                round_cache_hits += 1
                            tool_result = result_box.get("text") or ""
                        else:
                            tool_result = (
                                f"Unknown tool '{call_name}'. Answer with what you already have; "
                                "do not emit tool_call XML."
                            )
                            yield {
                                "type": "tool-output-error",
                                "toolCallId": call_id,
                                "errorText": tool_result,
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)

                        yield {"type": "finish-step"}
                        await asyncio.sleep(0)
                        title_part = titles.poll()
                        if title_part:
                            yield title_part
                            await asyncio.sleep(0)

                        round_assistant_calls.append(
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": call_name,
                                    "arguments": call.get("arguments") or "{}",
                                },
                            }
                        )
                        round_tool_msgs.append(
                            {"role": "tool", "tool_call_id": call_id, "content": tool_result}
                        )

                    chat_messages_payload.append(
                        {
                            "role": "assistant",
                            "content": decision.get("content"),
                            "tool_calls": round_assistant_calls,
                        }
                    )
                    chat_messages_payload.extend(round_tool_msgs)

                    if checkpoint_msg is not None:
                        try:
                            chat_messages_payload.remove(checkpoint_msg)
                        except ValueError:
                            pass
                        checkpoint_msg = None

                    if round_calls and round_cache_hits == round_calls:
                        stalled_rounds += 1
                    else:
                        stalled_rounds = 0

                    if stalled_rounds >= _MAX_STALLED_ROUNDS:
                        logger.info(
                            "chat.tool_loop_stalled",
                            tool_rounds=tool_rounds,
                            stalled_rounds=stalled_rounds,
                        )
                        chat_messages_payload.append(
                            {
                                "role": "user",
                                "content": _NO_PROGRESS_PROMPT.format(rounds=stalled_rounds),
                            }
                        )
                        decision = None
                        break

                    if _should_emit_checkpoint(
                        did_prepack=did_prepack,
                        tool_rounds=tool_rounds,
                        prepack_base=prepack_base,
                    ):
                        checkpoint_msg = {
                            "role": "user",
                            "content": _ROUND_CHECKPOINT_PROMPT.format(rounds=tool_rounds),
                        }
                        chat_messages_payload.append(checkpoint_msg)
                    else:
                        checkpoint_msg = None

                    yield _status("thinking")
                    await asyncio.sleep(0)
                    decision = _coerce_tool_decision(
                        await gateway.chat_with_tools(
                            chat_messages_payload,
                            tools=tools,
                            tool_choice=(
                                "required"
                                if _force_tool_use(context_data, continuation=True)
                                else "auto"
                            ),
                        )
                    )

                if checkpoint_msg is not None:
                    try:
                        chat_messages_payload.remove(checkpoint_msg)
                    except ValueError:
                        pass
                    checkpoint_msg = None

                yield _status("streaming")
                await asyncio.sleep(0)
                title_part = titles.poll()
                if title_part:
                    yield title_part
                    await asyncio.sleep(0)
                yield {"type": "start-step"}
                await asyncio.sleep(0)
                yield {"type": "text-start", "id": message_id}
                await asyncio.sleep(0)

                # Drop leftover structured/text tool intents — we must answer now.
                tool_turn_content: str | None = None
                if decision:
                    tool_turn_content = _sanitize_assistant_output(
                        decision.get("content") or ""
                    ) or None
                    if decision.get("tool_calls"):
                        decision = {
                            **decision,
                            "tool_calls": [],
                            "content": tool_turn_content,
                        }

                task_kind = refine_task_kind(task_kind, context_data, mode=mode)
                prefer_scaffold = prefer_scaffold_for_kind(task_kind, mode=mode)
                content_spans = content_span_count(context_data.get("symbols"))
                context_data = attach_ledger(context_data, task_kind=task_kind)

                # Live token forwarding: paint words as the model produces them
                # instead of buffering the whole answer into one text-delta.
                delta_q: asyncio.Queue[str | None] = asyncio.Queue()
                streamed_raw: list[str] = []

                async def _on_answer_delta(delta: str) -> None:
                    if delta:
                        streamed_raw.append(delta)
                        await delta_q.put(delta)

                async def _produce_final_answer() -> tuple[str, dict[str, Any]]:
                    try:
                        return await generate_final_answer(
                            gateway,
                            chat_messages_payload,
                            tool_turn_content=tool_turn_content,
                            force_prompt=_pick_force_prompt(
                                task_kind,
                                content_spans=content_spans,
                                assemble_failed=assemble_failed,
                            ),
                            on_delta=_on_answer_delta,
                        )
                    finally:
                        await delta_q.put(None)

                answer_task = asyncio.create_task(_produce_final_answer())
                while True:
                    piece = await delta_q.get()
                    if piece is None:
                        break
                    yield {
                        "type": "text-delta",
                        "id": message_id,
                        "delta": piece,
                    }
                    await asyncio.sleep(0)
                answer, gen_meta = await answer_task
                if not answer:
                    answer = (
                        _EMPTY_ANSWER_FALLBACK
                        if tool_rounds
                        else _NO_TOOL_EMPTY_ANSWER_FALLBACK
                    )
                    if not streamed_raw:
                        yield {
                            "type": "text-delta",
                            "id": message_id,
                            "delta": answer,
                        }
                        await asyncio.sleep(0)
                        streamed_raw.append(answer)

                try:
                    if should_skip_verification(task_kind):
                        raise _SkipVerification
                    from app.intelligence.answer_verifier import verify_answer
                    from app.intelligence.obligation_planner import (
                        obligation_coverage,
                        plan_obligations,
                    )

                    content_rows = _content_evidence_rows(context_data)
                    if (
                        task_kind in {EXPLAIN, DEBUG, CHANGE_EXISTING}
                        and not content_rows
                        and context_data.get("work_items")
                    ):
                        context_data["task_kind"] = task_kind
                        raise _SkipVerification
                    # Metrics-only answers are grounded in LIVE METRICS, not read_file spans.
                    if (
                        task_kind in {EXPLAIN, DEBUG, CHANGE_EXISTING}
                        and not content_rows
                        and _has_live_metrics_evidence(context_data)
                    ):
                        context_data["task_kind"] = task_kind
                        raise _SkipVerification
                    if task_kind in {EXPLAIN, DEBUG, CHANGE_EXISTING} and not content_rows:
                        answer = (
                            "Insufficient evidence in the indexed codebase to answer "
                            "this question reliably. Prism is abstaining rather than "
                            "inventing code facts."
                        )
                        context_data["verification"] = {
                            "ok": False,
                            "abstain": True,
                            "status": "insufficient_evidence",
                            "unsupported_claims": [],
                            "missing_obligations": [],
                            "warnings": ["No read_file content spans in the evidence pack"],
                        }
                        context_data["task_kind"] = task_kind
                        raise _SkipVerification
                    evidence_rows = (
                        content_rows if task_kind != IMPLEMENT_NEW else _all_evidence_rows(context_data)
                    )
                    require_quotes = task_kind in {EXPLAIN, DEBUG, CHANGE_EXISTING}
                    obl_plan = plan_obligations(user_text)
                    coverage = obligation_coverage(obl_plan, evidence_rows)
                    missing = [
                        str(m.get("id") or m.get("description") or "")
                        for m in (coverage.get("missing") or [])
                        if m
                    ]
                    report = verify_answer(
                        answer=answer,
                        evidence_rows=evidence_rows,
                        missing_obligations=missing,
                        require_quotes=require_quotes,
                    )
                    # Verifier flagged incomplete generation — one more continue after the
                    # length/truncation continue (at most one incomplete pass).
                    if (
                        getattr(report, "status", None) == "incomplete_generation"
                        and not gen_meta.get("incomplete_continue")
                    ):
                        cont_payload = list(chat_messages_payload)
                        cont_payload.append({"role": "assistant", "content": answer})
                        cont_payload.append(
                            {"role": "user", "content": _CONTINUE_ANSWER_PROMPT}
                        )
                        try:
                            # Append live — continuation extends the painted answer.
                            cont_q: asyncio.Queue[str | None] = asyncio.Queue()

                            async def _on_cont_delta(delta: str) -> None:
                                if delta:
                                    streamed_raw.append(delta)
                                    await cont_q.put(delta)

                            async def _produce_cont() -> tuple[str, dict[str, Any]]:
                                try:
                                    return await _stream_completion(
                                        gateway,
                                        cont_payload,
                                        on_delta=_on_cont_delta,
                                    )
                                finally:
                                    await cont_q.put(None)

                            cont_task = asyncio.create_task(_produce_cont())
                            while True:
                                piece = await cont_q.get()
                                if piece is None:
                                    break
                                yield {
                                    "type": "text-delta",
                                    "id": message_id,
                                    "delta": piece,
                                }
                                await asyncio.sleep(0)
                            cont, cont_meta = await cont_task
                            gen_meta["incomplete_continue"] = True
                            if cont:
                                answer = f"{answer.rstrip()}\n{cont}".strip()
                                gen_meta["continued"] = True
                                gen_meta["chars"] = len(answer)
                                if cont_meta.get("finish_reason"):
                                    gen_meta["finish_reason"] = cont_meta.get("finish_reason")
                                report = verify_answer(
                                    answer=answer,
                                    evidence_rows=evidence_rows,
                                    missing_obligations=missing,
                                    require_quotes=require_quotes,
                                )
                        except Exception as cont_exc:
                            logger.warning(
                                "chat.incomplete_continue_failed", error=str(cont_exc)
                            )
                    if report.unsupported_claims and not report.abstain and report.status != (
                        "incomplete_generation"
                    ):
                        # Repair replaces the answer — buffer it; reconcile below
                        # so we can restart the text part instead of appending junk.
                        repair_prompt = _repair_prompt_for(report)
                        chat_messages_payload.append({"role": "user", "content": repair_prompt})
                        repaired_text, _repair_meta = await _stream_completion(
                            gateway, chat_messages_payload
                        )
                        if repaired_text and not looks_truncated(repaired_text):
                            answer = repaired_text
                            report = verify_answer(
                                answer=answer,
                                evidence_rows=evidence_rows,
                                missing_obligations=missing,
                                require_quotes=require_quotes,
                            )
                    status = getattr(report, "status", None) or (
                        "insufficient_evidence" if report.abstain else "verified_complete"
                    )
                    # Hard abstention: replace answer when evidence is insufficient.
                    # Do not rewrite incomplete_generation into abstain prose.
                    if status == "incomplete_generation":
                        pass
                    elif status == "insufficient_evidence" or (
                        report.abstain and not evidence_rows
                    ):
                        answer = (
                            "Insufficient evidence in the indexed codebase to answer "
                            "this question reliably. Prism is abstaining rather than "
                            "inventing code facts."
                        )
                    elif report.abstain and report.missing_obligations:
                        note = (
                            "Partial answer: some required evidence was not retrieved "
                            f"({', '.join(report.missing_obligations[:4])}). "
                            "Treat unsupported claims as provisional.\n\n"
                        )
                        if not answer.lower().startswith("partial answer"):
                            answer = note + answer
                    context_data["task_kind"] = task_kind
                    context_data["verification"] = {
                        **report.to_dict(),
                        "obligation_coverage": coverage,
                        "status": status,
                        "finish_reason": gen_meta.get("finish_reason"),
                        "continued": bool(gen_meta.get("continued")),
                        "chars": int(gen_meta.get("chars") or len(answer)),
                    }
                    # Prefer verified confidence for UI when available.
                    if status == "incomplete_generation":
                        # Honest partial — do not crush confidence as if evidence was missing.
                        if not isinstance(context_data.get("confidence"), (int, float)):
                            context_data["confidence"] = float(report.confidence)
                    elif isinstance(context_data.get("confidence"), (int, float)):
                        context_data["confidence"] = min(
                            float(context_data["confidence"]),
                            float(report.confidence),
                        )
                    else:
                        context_data["confidence"] = float(report.confidence)
                except _SkipVerification:
                    pass
                except Exception as exc:
                    logger.warning("chat.answer_verification_failed", error=str(exc))
                    context_data.setdefault("verification", {})
                    if isinstance(context_data["verification"], dict):
                        context_data["verification"].update(
                            {
                                "finish_reason": gen_meta.get("finish_reason"),
                                "continued": bool(gen_meta.get("continued")),
                                "chars": int(gen_meta.get("chars") or len(answer)),
                            }
                        )

                # Reconcile painted tokens with the post-verify final answer.
                # Common path: already streamed; only append a sanitize/continue suffix.
                # Replace path (repair/abstain): restart the text part so the UI
                # shows the verified text instead of appending a second copy.
                painted = _sanitize_assistant_output("".join(streamed_raw)) or "".join(
                    streamed_raw
                )
                if not painted:
                    if answer:
                        yield {
                            "type": "text-delta",
                            "id": message_id,
                            "delta": answer,
                        }
                        await asyncio.sleep(0)
                elif answer.startswith(painted):
                    remainder = answer[len(painted) :]
                    if remainder:
                        yield {
                            "type": "text-delta",
                            "id": message_id,
                            "delta": remainder,
                        }
                        await asyncio.sleep(0)
                elif answer and answer != painted:
                    yield {"type": "text-end", "id": message_id}
                    await asyncio.sleep(0)
                    message_id = f"{message_id}-final"
                    yield {"type": "text-start", "id": message_id}
                    await asyncio.sleep(0)
                    yield {
                        "type": "text-delta",
                        "id": message_id,
                        "delta": answer,
                    }
                    await asyncio.sleep(0)

                full_text_parts.append(answer)

                yield {"type": "text-end", "id": message_id}
                await asyncio.sleep(0)
                yield {"type": "finish-step"}
                await asyncio.sleep(0)
            except (asyncio.CancelledError, GeneratorExit):
                logger.info("chat.stream_cancelled", tool_rounds=tool_rounds)
                titles.settle()
                if full_text_parts:
                    partial_text = "".join(full_text_parts)
                    await self._persist_assistant_turn(conversation, partial_text, context_data)
                raise
            except Exception as exc:
                logger.warning("chat.stream_failed", error=str(exc))
                if title_task is not None:
                    title_task.cancel()
                if "rate limit" in str(exc).lower() or "ratelimiterror" in str(exc).lower():
                    error_text = (
                        "The LLM provider is rate-limiting requests right now. "
                        "Please wait a few seconds and try again."
                    )
                else:
                    error_text = "The model failed to respond. Please retry."
                yield {"type": "error", "errorText": error_text}
                await asyncio.sleep(0)
                yield {"type": "finish"}
                return

        title_part = await titles.resolve()
        if title_part:
            yield title_part
            await asyncio.sleep(0)

        assistant_text = (
            _sanitize_assistant_output("".join(full_text_parts)) or _EMPTY_ANSWER_FALLBACK
        )
        await self._persist_assistant_turn(conversation, assistant_text, context_data)

        if context_data:
            yield {"type": "data-context", "data": context_data}
        yield {
            "type": "message-metadata",
            "messageMetadata": {"createdAt": datetime.now(UTC).isoformat()},
        }
        yield {"type": "finish"}

    async def generate_canvas(
        self,
        user_id: UUID,
        conversation_id: UUID,
        draft_text: str,
        *,
        target_agent: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        conversation = await self._require_conversation(user_id, conversation_id)
        if conversation.mode != "enhance":
            raise ValidationError("Canvas generation is only available for 'enhance' conversations")
        project = await self._require_project(user_id, conversation.project_id)
        overlay_pid = await self._active_overlay_id(user_id, project.id)
        set_usage_context(
            user_id=str(user_id),
            project_id=str(project.id),
            conversation_id=str(conversation_id),
            operation=OP_CHAT_CANVAS,
        )

        pins, cleaned_draft = extract_pins(draft_text)
        if pins:
            conversation.pinned_work_keys = {
                "pins": [{"type": p.type, "value": p.value, "display": p.display} for p in pins]
            }
            await self._conversations.touch(conversation)
            draft_text = cleaned_draft or draft_text

        prior = await self._messages.list_for_conversation(conversation_id)

        await self._messages.add(
            ChatMessage(conversation_id=conversation_id, role="user", content=draft_text)
        )
        title_task: asyncio.Task[str] | None = None
        if not conversation.title:
            title_task = asyncio.create_task(
                self._generate_title(
                    draft_text, fallback=draft_text.strip()[:_TITLE_MAX] or "Enhanced prompt"
                )
            )
        titles = _TitleEmitter(conversation, title_task)

        message_id = f"msg_{uuid.uuid4().hex}"
        yield {"type": "start", "messageId": message_id}
        await asyncio.sleep(0)

        gateway = get_llm_gateway()
        full_text_parts: list[str] = []
        context_data: dict[str, Any] = {}

        if not gateway.is_configured():
            yield {"type": "start-step"}
            yield {"type": "text-start", "id": message_id}
            fallback = (
                "No LLM is configured on the server "
                "(llm_model / llm_service_account_file / llm_gcp_project)."
            )
            full_text_parts.append(fallback)
            yield {"type": "text-delta", "id": message_id, "delta": fallback}
            yield {"type": "text-end", "id": message_id}
            yield {"type": "finish-step"}
            await asyncio.sleep(0)
        else:
            try:
                tools = [
                    _SEARCH_TOOL,
                    _LIST_FILES_TOOL,
                    _READ_FILE_TOOL,
                    _GREP_TOOL,
                    _QUERY_METRICS_TOOL,
                ]
                work_tools_available = (
                    self._assembler._work_recall_factory is not None and self._db is not None
                )
                if work_tools_available:
                    tools.extend([_GET_WORK_TOOL, _SEARCH_WORK_TOOL, _INSPECT_CONTEXT_TOOL])
                try:
                    overview = self._assembler.project_overview(
                project.id, overlay_project_id=overlay_pid
            )
                except Exception as exc:
                    logger.warning("chat.project_overview_failed", error=str(exc))
                    overview = {"total_files": 0}
                project_preamble = _build_project_preamble(
                    project.name, overview, work_tools_available=work_tools_available
                )
                task_kind = classify_task_kind(draft_text, mode="enhance")
                pin_key = pinned_work_key_from_conversation(conversation)
                prefer_scaffold = prefer_scaffold_for_kind(task_kind, mode="enhance")
                canvas_system_prompt = _build_canvas_system_prompt(
                    target_agent, task_kind=task_kind
                )
                system_prompt = (
                    f"{canvas_system_prompt}\n\n{project_preamble}\n\n{_CANVAS_INVESTIGATE_PROMPT}"
                )
                canvas_messages: list[dict[str, Any]] = [
                    {"role": "system", "content": system_prompt},
                ]
                ledger = compact_ledger_message(prior)
                if ledger:
                    canvas_messages.append(ledger)
                canvas_messages.append({"role": "user", "content": draft_text})

                tool_rounds = 0
                stalled_rounds = 0
                checkpoint_msg: dict[str, Any] | None = None
                seen_search_queries: dict[str, dict[str, Any]] = {}
                seen_listings: dict[str, dict[str, Any]] = {}
                seen_reads: dict[str, dict[str, Any]] = {}
                seen_greps: dict[str, dict[str, Any]] = {}
                seen_metrics: dict[str, dict[str, Any]] = {}
                seen_work_items: dict[str, dict[str, Any]] = {}
                did_prepack = False
                assemble_failed = False
                skip_drill = False
                prepack_base = 0
                content_spans = 0
                context_data["task_kind"] = task_kind
                context_data.setdefault("query", draft_text)
                max_tool_rounds = tool_rounds + _post_prepack_max_rounds(did_prepack)
                decision = None
                if not skip_drill:
                    yield _status("searching")
                    await asyncio.sleep(0)
                    decision = _coerce_tool_decision(
                        await gateway.chat_with_tools(
                            canvas_messages,
                            tools=tools,
                            tool_choice=(
                                "required" if _force_tool_use(context_data) else "auto"
                            ),
                            include_reasoning=True,
                        )
                    )

                while (
                    decision
                    and (decision.get("tool_calls") or [])
                    and tool_rounds < max_tool_rounds
                ):
                    tool_rounds += 1
                    round_calls = 0
                    round_cache_hits = 0
                    round_assistant_calls: list[dict] = []
                    round_tool_msgs: list[dict] = []
                    round_reasoning = decision.get("reasoning")
                    if round_reasoning:
                        yield {"type": "reasoning-start", "id": message_id}
                        yield {"type": "reasoning-delta", "id": message_id, "delta": round_reasoning}
                        yield {"type": "reasoning-end", "id": message_id}
                        await asyncio.sleep(0)
                    for call in list(decision.get("tool_calls") or []):
                        round_calls += 1
                        call_id = call["id"]
                        call_name = call["name"]
                        try:
                            args = json.loads(call.get("arguments") or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        logger.info(
                            "chat.canvas_tool_dispatch",
                            tool=call_name,
                            round=tool_rounds,
                            args=args,
                        )

                        yield {"type": "start-step"}
                        await asyncio.sleep(0)
                        yield {
                            "type": "tool-input-start",
                            "toolCallId": call_id,
                            "toolName": call_name,
                            "dynamic": True,
                        }
                        await asyncio.sleep(0)

                        if call_name in {"get_work_item", "search_work", "inspect_context"}:
                            result_box: dict[str, Any] = {"text": ""}
                            async for event in self._emit_work_tool(
                                call_name=call_name,
                                args=args,
                                call_id=call_id,
                                project=project,
                                user_id=user_id,
                                context_data=context_data,
                                result_box=result_box,
                                seen_work_items=seen_work_items,
                                tool_rounds=tool_rounds,
                            ):
                                yield event
                                await asyncio.sleep(0)
                            tool_result = result_box.get("text") or ""
                            if result_box.get("cache_hit"):
                                round_cache_hits += 1
                        elif call_name == "query_metrics":
                            metrics_box: dict[str, Any] = {"cache_hit": False, "text": ""}
                            async for event in self._emit_query_metrics_tool(
                                args=args,
                                call_id=call_id,
                                project=project,
                                user_id=user_id,
                                user_text=draft_text,
                                context_data=context_data,
                                seen_metrics=seen_metrics,
                                tool_rounds=tool_rounds,
                                result_box=metrics_box,
                            ):
                                yield event
                            if metrics_box.get("cache_hit"):
                                round_cache_hits += 1
                            tool_result = metrics_box.get("text") or ""
                        elif call_name == "search_codebase":
                            search_query = (args.get("query") or "").strip() or draft_text
                            search_query = _merge_user_constraints_into_query(
                                draft_text, search_query
                            )
                            about_project_setup = args.get("about_project_setup")
                            if not isinstance(about_project_setup, bool):
                                about_project_setup = False
                            yield {
                                "type": "tool-input-available",
                                "toolCallId": call_id,
                                "toolName": call_name,
                                "input": {"query": search_query},
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)
                            normalized_query = search_query.strip().lower()
                            cached = seen_search_queries.get(normalized_query)
                            if cached is not None:
                                round_cache_hits += 1
                                tool_result = _cached_tool_result(
                                    cached, "search_codebase", tool_rounds
                                )
                                yield {
                                    "type": "tool-output-available",
                                    "toolCallId": call_id,
                                    "output": {**cached["output"], "cached": True},
                                    "dynamic": True,
                                }
                                await asyncio.sleep(0)
                            else:
                                yield _status("searching")
                                await asyncio.sleep(0)
                                try:
                                    assembled = await self._assembler.assemble(
                                        user_id=user_id,
                                        project_id=project.id,
                                        query=search_query,
                                        db_session=self._db,
                                        limit=_TOOL_SEARCH_LIMIT,
                                        self_correct=True,
                                        about_project_setup=bool(about_project_setup)
                                        or looks_like_stack_setup(search_query),
                                        overlay_project_id=overlay_pid,
                                        prefer_scaffold=prefer_scaffold,
                                        pinned_work_key=pin_key,
                                        include_memory=False,
                                        auto_read=True,
                                        event_query=draft_text,
                                    )
                                    round_context = assembled.to_retrieved_context()
                                    round_context["project_name"] = project.name
                                    context_block = format_context_block(round_context)
                                    if len(context_block) > _CHAT_CONTEXT_BLOCK_MAX_CHARS:
                                        context_block = (
                                            context_block[:_CHAT_CONTEXT_BLOCK_MAX_CHARS]
                                            + "\n... (truncated)\n[/Prism context]"
                                        )
                                    tool_result = (
                                        context_block
                                        or "No relevant evidence found in the codebase."
                                    )
                                    context_data = _merge_retrieved_context(
                                        context_data, round_context
                                    )
                                    symbols = round_context.get("symbols") or []
                                    files = list(
                                        dict.fromkeys(
                                            s.get("file_path")
                                            for s in symbols
                                            if s.get("file_path")
                                        )
                                    )[:5]
                                    search_output = {
                                        "query": search_query,
                                        "confidence": round_context.get("confidence"),
                                        "result_count": len(symbols),
                                        "files": files,
                                    }
                                    seen_search_queries[normalized_query] = {
                                        "result": tool_result,
                                        "output": search_output,
                                        "round": tool_rounds,
                                    }
                                    yield {
                                        "type": "tool-output-available",
                                        "toolCallId": call_id,
                                        "output": search_output,
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                                    yield _status(
                                        "grounding",
                                        sources=len(context_data.get("symbols") or []),
                                    )
                                    await asyncio.sleep(0)
                                except Exception as exc:
                                    logger.warning(
                                        "chat.canvas_context_retrieval_failed",
                                        error=str(exc),
                                        round=tool_rounds,
                                    )
                                    tool_result = (
                                        "Search failed or is temporarily unavailable. "
                                        "Do NOT invent file paths, APIs, or code behavior."
                                    )
                                    yield {
                                        "type": "tool-output-error",
                                        "toolCallId": call_id,
                                        "errorText": str(exc) or "Search failed",
                                        "dynamic": True,
                                    }
                                    await asyncio.sleep(0)
                        elif call_name in {"list_files", "read_file", "grep_files"}:
                            result_box: dict[str, Any] = {"text": ""}
                            if call_name == "list_files":
                                emitter = self._emit_list_files_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_listings=seen_listings,
                                    tool_rounds=tool_rounds,
                                    result_box=result_box,
                                )
                            elif call_name == "grep_files":
                                emitter = self._emit_grep_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_greps=seen_greps,
                                    tool_rounds=tool_rounds,
                                    result_box=result_box,
                                )
                            else:
                                emitter = self._emit_read_file_tool(
                                    args=args,
                                    call_id=call_id,
                                    call_name=call_name,
                                    project=project,
                                    user_id=user_id,
                                    overlay_pid=overlay_pid,
                                    seen_reads=seen_reads,
                                    tool_rounds=tool_rounds,
                                    context_data=context_data,
                                    reading_status="searching",
                                    emit_grounding_status=True,
                                    result_box=result_box,
                                )
                            async for event in emitter:
                                yield event
                                await asyncio.sleep(0)
                            if result_box.get("cache_hit"):
                                round_cache_hits += 1
                            tool_result = result_box.get("text") or ""
                        else:
                            tool_result = (
                                f"Unknown tool '{call_name}'. Answer with what you already "
                                "have; do not emit tool_call XML."
                            )
                            yield {
                                "type": "tool-output-error",
                                "toolCallId": call_id,
                                "errorText": tool_result,
                                "dynamic": True,
                            }
                            await asyncio.sleep(0)

                        yield {"type": "finish-step"}
                        await asyncio.sleep(0)
                        title_part = titles.poll()
                        if title_part:
                            yield title_part
                            await asyncio.sleep(0)

                        round_assistant_calls.append(
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": call_name,
                                    "arguments": call.get("arguments") or "{}",
                                },
                            }
                        )
                        round_tool_msgs.append(
                            {"role": "tool", "tool_call_id": call_id, "content": tool_result}
                        )

                    canvas_messages.append(
                        {
                            "role": "assistant",
                            "content": decision.get("content"),
                            "tool_calls": round_assistant_calls,
                        }
                    )
                    canvas_messages.extend(round_tool_msgs)

                    if checkpoint_msg is not None:
                        try:
                            canvas_messages.remove(checkpoint_msg)
                        except ValueError:
                            pass
                        checkpoint_msg = None

                    if round_calls and round_cache_hits == round_calls:
                        stalled_rounds += 1
                    else:
                        stalled_rounds = 0

                    if stalled_rounds >= _MAX_STALLED_ROUNDS:
                        logger.info(
                            "chat.canvas_tool_loop_stalled",
                            tool_rounds=tool_rounds,
                            stalled_rounds=stalled_rounds,
                        )
                        canvas_messages.append(
                            {
                                "role": "user",
                                "content": _NO_PROGRESS_PROMPT.format(rounds=stalled_rounds),
                            }
                        )
                        decision = None
                        break

                    if _should_emit_checkpoint(
                        did_prepack=did_prepack,
                        tool_rounds=tool_rounds,
                        prepack_base=prepack_base,
                    ):
                        checkpoint_msg = {
                            "role": "user",
                            "content": _ROUND_CHECKPOINT_PROMPT.format(rounds=tool_rounds),
                        }
                        canvas_messages.append(checkpoint_msg)
                    else:
                        checkpoint_msg = None

                    decision = _coerce_tool_decision(
                        await gateway.chat_with_tools(
                            canvas_messages,
                            tools=tools,
                            tool_choice=(
                                "required"
                                if _force_tool_use(context_data, continuation=True)
                                else "auto"
                            ),
                            include_reasoning=True,
                        )
                    )

                if checkpoint_msg is not None:
                    try:
                        canvas_messages.remove(checkpoint_msg)
                    except ValueError:
                        pass
                    checkpoint_msg = None

                task_kind = refine_task_kind(task_kind, context_data, mode="enhance")
                prefer_scaffold = prefer_scaffold_for_kind(task_kind, mode="enhance")
                content_spans = content_span_count(context_data.get("symbols"))
                context_data = attach_ledger(context_data, task_kind=task_kind)
                canvas_system_prompt = _build_canvas_system_prompt(
                    target_agent, task_kind=task_kind
                )
                if canvas_messages and canvas_messages[0].get("role") == "system":
                    canvas_messages[0]["content"] = (
                        f"{canvas_system_prompt}\n\n{project_preamble}\n\n{_CANVAS_INVESTIGATE_PROMPT}"
                    )

                if decision and decision.get("tool_calls"):
                    canvas_messages.append(
                        {
                            "role": "assistant",
                            "content": _sanitize_assistant_output(decision.get("content") or "")
                            or None,
                        }
                    )
                write_now = _CANVAS_WRITE_NOW_PROMPT
                if assemble_failed:
                    write_now = (
                        "Search failed. Output only ## Task (restating the draft) and "
                        "## Open Questions. Do not invent existing APIs, modules, or file paths."
                    )
                mandatory_oqs = context_data.get("mandatory_open_questions") or []
                if mandatory_oqs:
                    write_now += (
                        "\n\nCONTRACT GAPS — these were NOT found in the indexed codebase:\n"
                        + "\n".join(f"- {q}" for q in mandatory_oqs)
                        + "\nEach gap MUST appear as a bullet under ## Open Questions. "
                        "Do NOT invent their implementation details."
                    )
                canvas_messages.append({"role": "user", "content": write_now})

                yield _status("streaming")
                await asyncio.sleep(0)
                title_part = titles.poll()
                if title_part:
                    yield title_part
                    await asyncio.sleep(0)

                conclusion_reasoning = (decision.get("reasoning") if decision else None) or ""
                if conclusion_reasoning:
                    yield {"type": "reasoning-start", "id": message_id}
                    yield {"type": "reasoning-delta", "id": message_id, "delta": conclusion_reasoning}
                    yield {"type": "reasoning-end", "id": message_id}
                    await asyncio.sleep(0)

                yield {"type": "start-step"}
                await asyncio.sleep(0)
                yield {"type": "text-start", "id": message_id}
                await asyncio.sleep(0)
                stream_meta: dict[str, Any] = {}
                reasoning_open = False
                async for raw_item in gateway.stream_chat(
                    canvas_messages, meta=stream_meta, emit_reasoning=True
                ):
                    item = cast(dict[str, str], raw_item)
                    if item["type"] == "reasoning":
                        if not reasoning_open:
                            yield {"type": "reasoning-start", "id": message_id}
                            await asyncio.sleep(0)
                            reasoning_open = True
                        yield {"type": "reasoning-delta", "id": message_id, "delta": item["delta"]}
                        await asyncio.sleep(0)
                        continue
                    if reasoning_open:
                        yield {"type": "reasoning-end", "id": message_id}
                        await asyncio.sleep(0)
                        reasoning_open = False
                    full_text_parts.append(item["delta"])
                    yield {"type": "text-delta", "id": message_id, "delta": item["delta"]}
                    await asyncio.sleep(0)
                if reasoning_open:
                    yield {"type": "reasoning-end", "id": message_id}
                    await asyncio.sleep(0)

                # One continuation pass if the model was cut off mid-section — keeps
                # a truncated canvas from being saved and shown as final.
                full_so_far = "".join(full_text_parts)
                if stream_meta.get("finish_reason") == "length" or looks_truncated(full_so_far):
                    yield _status("continuing")
                    await asyncio.sleep(0)
                    continuation_messages = canvas_messages + [
                        {"role": "assistant", "content": full_so_far},
                        {"role": "user", "content": _CONTINUE_ANSWER_PROMPT},
                    ]
                    try:
                        async for delta in gateway.stream_chat(continuation_messages):
                            full_text_parts.append(delta)
                            yield {"type": "text-delta", "id": message_id, "delta": delta}
                            await asyncio.sleep(0)
                    except Exception as cont_exc:
                        logger.warning("chat.canvas_continue_failed", error=str(cont_exc))

                yield {"type": "text-end", "id": message_id}
                await asyncio.sleep(0)
                yield {"type": "finish-step"}
                await asyncio.sleep(0)
            except (asyncio.CancelledError, GeneratorExit):
                logger.info("chat.canvas_generate_cancelled")
                titles.settle()
                from app.intelligence.canvas_verifier import should_persist_canvas_partial

                if full_text_parts and should_persist_canvas_partial(
                    cancelled=True, verified_ok=False
                ):
                    partial_text = "".join(full_text_parts)
                    await self._conversations.update_canvas_content(conversation, partial_text)
                    await self._messages.add(
                        ChatMessage(
                            conversation_id=conversation_id,
                            role="assistant",
                            content=partial_text,
                            retrieved_context=context_data or None,
                        )
                    )
                raise
            except Exception as exc:
                logger.warning("chat.canvas_generate_failed", error=str(exc))
                if title_task is not None:
                    title_task.cancel()
                if "rate limit" in str(exc).lower() or "ratelimiterror" in str(exc).lower():
                    error_text = (
                        "The LLM provider is rate-limiting requests right now. "
                        "Please wait a few seconds and try again."
                    )
                else:
                    error_text = "The model failed to respond. Please retry."
                yield {"type": "error", "errorText": error_text}
                await asyncio.sleep(0)
                yield {"type": "finish"}
                return

        title_part = await titles.resolve()
        if title_part:
            yield title_part
            await asyncio.sleep(0)

        canvas_text = _sanitize_canvas_output("".join(full_text_parts) or "(no response)")
        from app.intelligence.canvas_verifier import (
            CanvasVerification,
            listing_dirs_from_context,
            should_persist_canvas_partial,
            strip_canvas,
            verify_canvas,
        )

        skip_verify = "No LLM is configured" in canvas_text
        canvas_kind = context_data.get("task_kind") or classify_task_kind(
            draft_text, mode="enhance"
        )
        canvas_report = CanvasVerification(ok=True)
        analog_dirs = listing_dirs_from_context(context_data)
        if not skip_verify:
            canvas_report = verify_canvas(
                text=canvas_text,
                task_kind=canvas_kind,
                symbols=context_data.get("symbols") or [],
                listing_dirs=analog_dirs,
                seam_paths=list(context_data.get("seam_paths") or []),
                query=draft_text,
            )
        if not canvas_report.ok and gateway.is_configured():
            repair = _CANVAS_REPAIR_PROMPT.format(
                violations="\n".join(f"- {v}" for v in canvas_report.violations[:8])
            )
            try:
                repaired, _meta = await _stream_completion(
                    gateway,
                    [
                        {"role": "system", "content": "Rewrite the enhance prompt."},
                        {"role": "assistant", "content": canvas_text},
                        {"role": "user", "content": repair},
                    ],
                )
                if repaired:
                    repaired_text = _sanitize_canvas_output(repaired)
                    repaired_report = verify_canvas(
                        text=repaired_text,
                        task_kind=canvas_kind,
                        symbols=context_data.get("symbols") or [],
                        listing_dirs=analog_dirs,
                        seam_paths=list(context_data.get("seam_paths") or []),
                        query=draft_text,
                    )
                    if repaired_report.ok:
                        canvas_text = repaired_text
                        canvas_report = repaired_report
                    else:
                        canvas_text = strip_canvas(
                            repaired_text,
                            _extract_canvas_task(repaired_text, draft_text),
                            repaired_report.violations,
                        )
                        canvas_report = repaired_report
                        canvas_report.stripped = True
                        context_data["canvas_stripped"] = True
            except Exception as repair_exc:
                logger.warning("chat.canvas_verify_repair_failed", error=str(repair_exc))
                canvas_text = strip_canvas(
                    canvas_text,
                    _extract_canvas_task(canvas_text, draft_text),
                    canvas_report.violations,
                )
                canvas_report.stripped = True
                context_data["canvas_stripped"] = True
        elif not canvas_report.ok:
            canvas_text = strip_canvas(
                canvas_text,
                _extract_canvas_task(canvas_text, draft_text),
                canvas_report.violations,
            )
            canvas_report.stripped = True
            context_data["canvas_stripped"] = True
        context_data["task_kind"] = canvas_kind
        context_data["verification"] = canvas_report.to_dict()
        if should_persist_canvas_partial(
            cancelled=False, verified_ok=canvas_report.ok or canvas_report.stripped
        ):
            await self._conversations.update_canvas_content(conversation, canvas_text)
        await self._messages.add(
            ChatMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=canvas_text,
                retrieved_context=context_data or None,
            )
        )

        if context_data:
            yield {"type": "data-context", "data": context_data}
        yield {
            "type": "message-metadata",
            "messageMetadata": {"createdAt": datetime.now(UTC).isoformat()},
        }
        yield {"type": "finish"}

    async def update_canvas(
        self,
        user_id: UUID,
        conversation_id: UUID,
        content: str,
        *,
        checkpoint: bool = False,
        label: str | None = None,
    ) -> ChatConversation:
        conversation = await self._require_conversation(user_id, conversation_id)
        if conversation.mode != "enhance":
            raise ValidationError("Only 'enhance' conversations have a canvas")
        if checkpoint and conversation.canvas_content and conversation.canvas_content != content:
            history = list(conversation.canvas_history or [])
            history.append(
                {
                    "id": uuid.uuid4().hex,
                    "content": conversation.canvas_content,
                    "created_at": datetime.now(UTC).isoformat(),
                    "label": label,
                }
            )
            conversation.canvas_history = history[-_MAX_CANVAS_HISTORY:]
        return await self._conversations.update_canvas_content(conversation, content)

    async def list_canvas_revisions(
        self, user_id: UUID, conversation_id: UUID
    ) -> list[dict[str, Any]]:
        conversation = await self._require_conversation(user_id, conversation_id)
        if conversation.mode != "enhance":
            raise ValidationError("Only 'enhance' conversations have a canvas")
        return list(conversation.canvas_history or [])

    async def restore_canvas_revision(
        self, user_id: UUID, conversation_id: UUID, revision_id: str
    ) -> ChatConversation:
        conversation = await self._require_conversation(user_id, conversation_id)
        if conversation.mode != "enhance":
            raise ValidationError("Only 'enhance' conversations have a canvas")
        history = list(conversation.canvas_history or [])
        idx = next((i for i, entry in enumerate(history) if entry.get("id") == revision_id), None)
        if idx is None:
            raise NotFoundError("CanvasRevision", revision_id)
        entry = history.pop(idx)
        if conversation.canvas_content:
            history.append(
                {
                    "id": uuid.uuid4().hex,
                    "content": conversation.canvas_content,
                    "created_at": datetime.now(UTC).isoformat(),
                    "label": "Before restore",
                }
            )
        conversation.canvas_history = history[-_MAX_CANVAS_HISTORY:]
        return await self._conversations.update_canvas_content(conversation, entry["content"])
