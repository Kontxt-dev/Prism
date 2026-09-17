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

## Companion plugin: prism-concise (recommended), ponytail (situational)

- **prism-concise** (this repo, `skills/prism-concise/`, v2) governs *how Claude
  talks*: a "stopping ladder" finds the shortest level of detail that resolves the
  question and stops there, `path:line` pointers instead of re-pasted code, never
  cuts a fact or caveat for brevity. Original content — not a copy of either source
  below — written for output-token economy specifically rather than general
  readability, which is why it deliberately skips mandates that cost tokens for
  clarity's sake (forced per-turn state recaps, forced time estimates). Ideas it
  draws on, credited rather than copied:
  - ponytail's "stop at the rung that already holds" ladder, adapted from
    code-minimalism to explanation-sizing.
  - [i-have-adhd](https://github.com/ayghri/i-have-adhd)'s action-first,
    no-preamble, no-recap shape.

  Measured clean win (v1) paired with the hook: output tokens down 21-33% across a
  4-prompt Q&A eval, no turn increase.
- **[ponytail](https://github.com/dietrichgebert/ponytail)** (third-party, MIT) governs
  *what code Claude writes*: YAGNI, reuse-before-write, stdlib/native before a new
  dependency, shortest correct diff. Independently benchmarked -54% LOC / -22% tokens /
  -20% cost / -27% time vs no skill on coding tasks, 100% safe — but it's a
  **code-writing** skill. Measured on a pure Q&A eval (explain-the-codebase questions,
  nothing written or edited) it made cost *worse* (+8.7-8.8% on the two hardest
  prompts): its "trace the whole thing first" instinct still fires on explanation
  tasks, adding exploration with no code-minimalism payoff to offset it. Enable it for
  sessions that write/edit code, not for pure Q&A — install and toggle with
  `/ponytail` per-session rather than leaving it on at user scope.

Install as real plugins (not loose skill files):

```bash
claude plugin marketplace add <path-to-this-repo>/extension-claude/claude-code
claude plugin install prism-concise@prism-claude-code

# optional, situational — see above
claude plugin marketplace add dietrichgebert/ponytail
claude plugin install ponytail@ponytail
claude plugin disable ponytail@ponytail   # off by default; /ponytail to turn on per-session
```

`/prism-concise` and `/ponytail` to turn each on for the session; "stop prism-concise" /
"stop ponytail" to turn off.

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
