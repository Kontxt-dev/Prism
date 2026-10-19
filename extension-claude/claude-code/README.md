# Prism for Claude Code (CLI hook)

Feeds Prism's indexed project context into Claude Code sessions, so `claude` starts
with real project knowledge instead of a blank slate. Sibling integration to this
folder's browser extension (`extension-claude/`) — same idea, CLI instead of DOM.

What it installs (all via Prism Agent, see Setup):

| Piece | What it does |
|---|---|
| `SessionStart` hook | The ticket named by the git branch (`feat/PAY-12-retry` → PAY-12): description, requirements, constraints, out-of-scope, linked code. Plus a one-line pointer to the MCP tools. After compaction, re-injects the PreCompact snapshot. No broad "onboarding" retrieval: a fixed query rarely hit the code a session was about to touch. |
| `UserPromptSubmit` hook | Tickets named in the prompt (once per session), plus targeted retrieval with a **4s budget** — over budget injects nothing instead of stalling the turn. Follow-ups ("yes", "continue", slash commands, <3 words) skip retrieval entirely. |
| `PreCompact` hook | Saves tickets, files changed and the last few user requests locally (for re-injection) and to Prism memory. |
| `PostToolUse(Read)` hook | Relevance feedback: which injected files Claude actually opened. |
| `Stop` hook | Per-turn token usage, **one count per API message** — Claude Code writes one transcript line per content block, each repeating the message's usage, so summing lines overcounted ~1.8x. |
| `prism` MCP server (`prism_mcp.py`) | `outline`, `symbol`, `references`, `ticket`, `logs`, `metrics`, `search`, `remember`. The index says *where*; bodies are read from disk so they're never stale (a moved symbol is relocated by name and flagged). `logs` pulls live ES/Splunk (digest fallback). `metrics` queries live Grafana/Prometheus (catalog discovery + alert webhooks). Tools list is empty outside indexed projects. |
| `prism-build` skill | How to make a change: ticket as spec → locate via the index → ponytail's solution ladder → smallest complete diff → run covering tests → report. |

Backend endpoints (device-token auth, `/api/v1/extension/...`): `code/outline`, `code/symbols`, `code/references`, `work/ticket`, `work/logs`, `work/metrics`, `remember`, plus the existing `context`, `projects`, `claude-code/usage`. Metrics-shaped prompts also inject LIVE METRICS (series + dashboard title/UID/panels) via UserPromptSubmit.

**Sizing:** retrieval output is capped at 1200 chars, ~80 chars per snippet, cut on line boundaries; tickets at 2500 chars; the compaction snapshot at 1500.

**Server-side cache:** `/extension/context` caches the full assembled result keyed by (project, index generation, query, limit) — opt-in via `cache_ttl_seconds` on `GPTIntegrationService.get_context`, only extension/hook callers use it.

**Kill switch:** `PRISM_CLAUDE_CODE_DISABLED=1` makes the hook and MCP server inert for that process — used by the A/B harness below.

## Measuring it: `scripts/claude_code_ab.py`

Runs the same tasks headless with Prism on and off, each in a fresh git worktree at HEAD, alternating arms, and reports median tokens, cost, turns, time, Read/Grep/Glob calls, prism tool calls, diff size and an optional per-task check command:

```bash
python3 scripts/claude_code_ab.py --repo ~/code/shop --tasks tasks.json --runs 3 --model claude-haiku-4-5 --max-budget-usd 1
# tasks.json: [{"id": "retry", "prompt": "PAY-12: retry failed charges", "check": "pytest tests/test_billing.py -q"}]
```

Real, billed API calls. The repo's directory name must match the Prism project name.

## Companion skills: prism-build (installed with the hook), prism-concise, ponytail

- **prism-build** (`skills/prism-build/`) governs *how Claude makes a change*.
  Installed and toggled together with the hook because it directs Claude to the
  prism MCP tools. Solution ladder and "lazy, not negligent" rules adapted from
  ponytail (MIT, credited in the skill); the rest is Prism-specific: the ticket
  is the spec, `references` before changing behaviour, covering tests run
  before reporting.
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

Easiest install: open **Prism Agent** → **Claude Code** section → toggle
**Prism Concise skill**. `prism-concise` is just one `SKILL.md` (no hooks,
commands, or MCP servers), so the agent installs it straight to Claude
Code's personal skills directory (`~/.claude/skills/prism-concise/SKILL.md`)
— no `claude plugin` commands, no pairing needed for this toggle
specifically. Disabling flips the documented `skillOverrides` setting
(`~/.claude/settings.json`) without deleting the file, so re-enabling is
instant. See `agent/internal/claudecode/skill.go` for the install/toggle
logic.

Manual install (no desktop agent, or you prefer the CLI) works the same as
any other plugin:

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

That's it — writes `prism_context_hook.py` and `prism_mcp.py` to
`~/.prism/hooks/`, saves the device token to `~/.prism/claude-code-token.json`,
adds the hook entries (`SessionStart`, `UserPromptSubmit`, `PreCompact`,
`PostToolUse`, `Stop`) to `~/.claude/settings.json`, registers the `prism`
MCP server under `mcpServers` in `~/.claude.json` (only that key is touched;
it refuses to overwrite a server named `prism` that isn't ours), and installs
`~/.claude/skills/prism-build/SKILL.md`. Re-enabling replaces our entries, so
upgrades pick up new matchers and timeouts. Toggling off removes the hook
entries and MCP registration and turns prism-build off via `skillOverrides`
(files and token are left in place, harmless, and reused if you re-enable).

The **Prism Concise skill** toggle in the same section is independent of
this pairing — see "Easiest install" above.

## Claude Code usage on the Prism dashboard

Once the hook is enabled, the `Stop` hook reports each turn's token usage
(input/output/cache tokens and model — no prompt or response text) back to
Prism, computed by diffing the turn's transcript file. No cost is
calculated or shown: Claude Code hooks never expose pricing, only token
counts. See it on Prism's usage dashboard under the **Claude Code** panel.

## Scope: indexed projects only

The hook is wired into `~/.claude/settings.json`, which is global — it fires
in every `claude` CLI session on the machine, not just Prism projects. To
avoid injecting nothing (and reporting token usage) for repos Prism has
never indexed, the hook fetches `GET /extension/projects` on first use per
machine, caches the indexed project names for 5 minutes, and skips
everything — context injection and usage reporting alike — for any project
whose `index_status` isn't at least `ready_structural`. A project not in
Prism at all, or still `pending`/`failed`/`cancelled`, is a no-op. If the
projects list can't be fetched at all (Prism unreachable, first run before
any successful fetch), it fails closed — treats the project as unindexed
rather than guessing.

## Notes

- If the hook runs without a device token configured, or Prism is unreachable,
  it exits silently (exit 0, no output) — it never blocks a Claude Code session.
- Project identity is the working directory's folder name, matching how Prism
  Agent registers repos (`agent/internal/repos/discover.go`).
- Each paired "Claude Code" device is separate from your `claude.ai` browser
  extension device — revoke independently from Connections.
- See `agent/internal/claudecode/claudecode.go` for the hook install/uninstall
  logic, `agent/internal/claudecode/skill.go` for the skill install/toggle
  logic, and `settings.example.json` in this folder for what gets written.
