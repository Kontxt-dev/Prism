# Prism for Claude Code (CLI hook)

Feeds Prism's indexed project context into Claude Code sessions, so `claude` starts
with real project knowledge instead of a blank slate. Sibling integration to this
folder's browser extension (`extension-claude/`) — same idea, CLI instead of DOM.

Two hooks:
- `SessionStart` — injects a small project overview when a session starts, resumes, or is cleared.
- `UserPromptSubmit` — enriches a prompt with retrieved code/work-item context before Claude sees it.

Both call Prism's existing `/extension/context` endpoint (the same one the browser
extensions use) — no new backend surface, just a new caller.

**Dedup:** a one-shot `claude -p` call fires SessionStart and the first UserPromptSubmit
back to back for the same turn. Firing two broad-context fetches for one turn is pure
overhead, so UserPromptSubmit skips its own fetch when it lands within 120s of a
SessionStart injection in the same session — subsequent prompts in a resumed session
still get their own targeted fetch. State lives in `~/.prism/hook-state/`, self-cleaning.

**Sizing:** SessionStart pulls 4 results with no memories section; UserPromptSubmit
pulls 6 with up to 4 memories. Output is capped at 2500 chars total, ~120 chars per
code snippet — tuned down from an earlier version that injected up to 6000 chars and
measurably added more tokens than it saved on anything but the broadest queries.

**Server-side cache:** `/extension/context` caches the full assembled result for 90s,
keyed by (project, index generation, query, limit) — opt-in via `cache_ttl_seconds` on
`GPTIntegrationService.get_context`, only extension/hook callers use it. Makes repeat
identical queries (SessionStart's fixed onboarding query, above all) return instantly
instead of re-running full retrieval. Requires a backend restart to pick up.

## Companion plugins: ponytail + prism-concise

Two skills, two different axes of the same problem — pair them:

- **[ponytail](https://github.com/dietrichgebert/ponytail)** (third-party, MIT) governs
  *what code Claude writes*: YAGNI, reuse-before-write, stdlib/native before a new
  dependency, shortest correct diff. Benchmarked -54% LOC / -22% tokens / -20% cost /
  -27% time vs no skill, 100% safe. Its "look before you write, reuse what's already in
  the codebase" ladder is exactly the behavior that makes the hook's injected context
  worth having — Claude trusting a pointer instead of re-deriving it.
- **prism-concise** (this repo, `skills/prism-concise/`) governs *how Claude talks*:
  no preamble/recap/filler, `path:line` pointers instead of re-pasted code, never
  cuts a fact or caveat for brevity.

Install both as real plugins (not loose skill files):

```bash
claude plugin marketplace add dietrichgebert/ponytail
claude plugin install ponytail@ponytail

claude plugin marketplace add <path-to-this-repo>/extension-claude/claude-code
claude plugin install prism-concise@prism-claude-code
```

`/ponytail` and `/prism-concise` to turn each on; "stop ponytail" / "stop prism-concise"
to turn off. Both persist for the session once invoked.

## Setup: Prism Agent (single source of truth)

`prism_context_hook.py` in this folder is reference-only — don't run it by hand.
**Prism Agent** (the desktop app, `agent/`) owns pairing, deploying the script,
and wiring/unwiring it in `~/.claude/settings.json`:

1. Prism web app → **Connections** → **Claude Code** → Connect → copy the code.
2. Open Prism Agent → **Claude Code** section → paste the code → Connect.
3. Toggle **Enable in Claude Code**.

That's it — writes the script to `~/.prism/hooks/prism_context_hook.py`, saves
the device token to `~/.prism/claude-code-token.json`, and adds the hook entries
to `~/.claude/settings.json`. Toggling off removes the hook entries again
(the script file and token are left in place, harmless, and reused if you
re-enable).

## Notes

- If the hook runs without a device token configured, or Prism is unreachable,
  it exits silently (exit 0, no output) — it never blocks a Claude Code session.
- Project identity is the working directory's folder name, matching how Prism
  Agent registers repos (`agent/internal/repos/discover.go`).
- Each paired "Claude Code" device is separate from your `claude.ai` browser
  extension device — revoke independently from Connections.
- See `agent/internal/claudecode/claudecode.go` for the install/uninstall logic
  and `settings.example.json` in this folder for what gets written.
