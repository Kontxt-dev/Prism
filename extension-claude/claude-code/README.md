# Prism for Claude Code (CLI hook)

Feeds Prism's indexed project context into Claude Code sessions, so `claude` starts
with real project knowledge instead of a blank slate. Sibling integration to this
folder's browser extension (`extension-claude/`) — same idea, CLI instead of DOM.

Two hooks:
- `SessionStart` — injects a project overview when a session starts, resumes, or is cleared.
- `UserPromptSubmit` — enriches each prompt with retrieved code/work-item context before Claude sees it.

Both call Prism's existing `/extension/context` endpoint (the same one the browser
extensions use) — no new backend surface, just a new caller.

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
