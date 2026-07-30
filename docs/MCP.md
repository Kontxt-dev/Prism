# Prism MCP

Prism exposes context tools for Cursor, Claude Code, and other MCP hosts.

## Recommended: Prism Agent one-click Enable

1. Install and pair **Prism Agent** (same flow as indexing).
2. In the agent window, set your **Active project ID**.
3. Click **Enable Cursor** and/or **Enable Claude Code**.
4. Restart that tool once.

Agent will:

- Write user-level MCP config pointing at the local `prism-mcp` stdio binary (`PRISM_PROVIDER` set per host)
- For Cursor:
  - install `~/.cursor/rules/prism.mdc` so the model calls `prism_context` first
  - install `~/.cursor/hooks.json` hooks that cache the user prompt, rewrite MCP `query`, and gate Grep/Glob/Task
- For Claude Code:
  - install `UserPromptSubmit` / `PreToolUse` / `SessionStart` hooks under `~/.prism/hooks/`
  - auto-inject full packs on new evidence, slim pointers when the pack hash is unchanged (anti-accumulation)
  - deny Grep/Glob/Agent/Task when a strong fresh pack is present
- Store auto-attach in `~/.prism/settings.json` (toggle with **Ctrl+Alt+P** on Windows / **Control+Option+P** on macOS)

Auth uses your existing agent pairing token (`prism_dev_…`) via `POST /api/v1/agent/context`. No separate API key is required.

Release zips include `PrismAgent`, `prism-agent` (CLI), and `prism-mcp` (stdio MCP).

### Local pack metadata

Every successful context fetch writes `~/.prism/packs/last.json` (confidence, answerable, paths, pack hash, strong flag). Hooks use this for slim inject and explore gates. Failures never break inject/MCP (fail-open).

### Cursor limitations

Cursor cannot inject `additional_context` from `beforeSubmitPrompt` today. Prism therefore:

1. Caches the user prompt on submit
2. Rewrites `prism_context` tool input to that prompt
3. Denies Grep/Glob/Task until Prism has been called this generation; denies again when the pack is strong

Delivery remains the MCP tool result (not a pasted prompt block like the browser extensions).

### Claude Code behavior

| Event | Behavior |
|-------|----------|
| `UserPromptSubmit` | Fetch pack; inject full text, or a short pointer if `pack_hash` matches this session |
| `PreToolUse` (Grep/Glob/Agent/Task) | Deny when last pack is strong and less than 10 minutes old |
| `SessionStart` | Slim path pointer from last pack (helps after compact) |

### Manual smoke matrix

| Check | Expected |
|-------|----------|
| Claude turn 1 with attach on | Full Prism block in context |
| Claude turn 2 same topic | Slim “pack unchanged” pointer |
| Claude Grep after strong pack | Denied with path hint |
| Cursor `prism_context` | Query matches user text (not explore plan) |
| Cursor Grep before Prism | Denied — call `prism_context` first |
| Cursor Grep after weak pack | Allowed |
| `auto_attach=false` | Empty MCP / no inject; Grep/Glob/Task/Explore gates **allow** (hooks read `settings.json`) |

Re-click **Enable Cursor** / **Enable Claude Code** after upgrading the agent so hook scripts and rules regenerate.

## Advanced: HTTP MCP (JWT / API key)

Prism also exposes an HTTP MCP-compatible API:

- `GET  /api/v1/mcp/tools`
- `POST /api/v1/mcp/tools/call`
- `GET  /api/v1/mcp/health`

Auth: Bearer JWT or `prism_sk_…` API key.

| Tool | Purpose |
|------|---------|
| `list_projects` | List projects for the user |
| `search` | Assemble code + memory + work evidence (includes `formatted_prompt`) |
| `fetch` | Fetch symbol graph context or focused re-search |
| `remember` | Write a durable fact into Prism memory |

### Example Cursor mcp.json (HTTP)

```json
{
  "mcpServers": {
    "prism": {
      "url": "http://localhost:8000/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_ACCESS_TOKEN"
      }
    }
  }
}
```

Prefer Agent Enable + stdio MCP for durable desktop auth. Browser ChatGPT/Claude continue to use the Prism extensions, which call the same ContextAssembler and now prefer backend `formatted_prompt`.
