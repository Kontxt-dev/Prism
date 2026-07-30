# Prism Agent — Desktop App

Prism Agent is a cross-platform desktop application that connects your computer to Prism with a few clicks — no terminal required.

## For users

1. Download **Prism Agent** for your OS (Windows `.exe`, macOS `.app`, Linux binary).
2. Open the app and enter the **pairing code** shown in Prism web → Projects → **Connect your computer**.
3. Keep the app running in the background.
4. In Prism web, pick a repository from your computer and click **Index**.
5. (Optional) Under **AI tools** in the agent:
   - Set **Active project ID**
   - Click **Enable Cursor** and/or **Enable Claude Code**
   - Toggle auto-attach or press **Ctrl+Alt+P** (Windows) / **Control+Option+P** (macOS)
   - Restart Cursor / Claude Code once after enabling

**Cursor Enable** installs MCP + `prism.mdc` + hooks (`beforeSubmitPrompt` prompt cache, `preToolUse` query rewrite + Grep/Task gates). Cursor cannot paste context on submit; packs arrive via `prism_context`.

**Claude Code Enable** installs MCP + CLAUDE.md snippet + hooks (`UserPromptSubmit` inject with slim/full anti-bloat, `PreToolUse` explore deny on strong packs, `SessionStart` slim pointer).

Successful fetches write `~/.prism/packs/last.json` for hook gating. See [docs/MCP.md](../docs/MCP.md) for the smoke matrix.

Release packages also include:

- `prism-mcp` — local stdio MCP server for Cursor / Claude Code (`PRISM_PROVIDER` env)
- `prism-agent` — CLI (`prism-agent context --query "..."`) used by the Claude Code hook

## Build from source

### Requirements

- Go 1.22+
- [Wails v2](https://wails.io/docs/gettingstarted/installation) (`go install github.com/wailsapp/wails/v2/cmd/wails@latest`)
- Windows: WebView2 (pre-installed on Windows 11)
- macOS: Xcode command line tools
- Linux: `sudo apt install libgtk-3-dev libwebkit2gtk-4.0-dev`

### Build installers

```bash
cd agent
go mod tidy
wails build
go build -o build/bin/prism-agent.exe ./cmd/prism-agent   # Windows
go build -o build/bin/prism-mcp.exe ./cmd/prism-mcp
```

Output: `agent/build/bin/PrismAgent.exe` (Windows) or platform equivalent, plus CLI/MCP binaries.

## Publish installers

Package for the current machine and update `releases/agent/manifest.json` (served by the API for one-click downloads in the web UI):

```powershell
# Windows
.\scripts\package-agent-release.ps1 -Platform windows-amd64
```

```bash
# macOS / Linux
./scripts/package-agent-release.sh darwin-arm64
```

Restart the backend (or `docker compose up -d`) so `/api/v1/agent/releases` serves the new zip from `releases/agent/`.

CI: push tag `agent-v1.0.0` or run the **Agent Release** GitHub Actions workflow to build all platforms.

## How pairing works

1. Web UI generates a 6-character code (valid 10 minutes).
2. Desktop app calls `POST /api/v1/agent/pair/claim` with system info.
3. Agent stores token in `~/.prism/agent-config.json`, starts heartbeats immediately, and sends them every 15s.
4. Repo discovery scans common project folders (not the entire profile tree), caches results for 3 minutes, and reads git metadata from `.git` files without spawning subprocesses.
5. When you index a repo in the web UI, Prism queues a command delivered on the next heartbeat.
6. Cursor / Claude Code context uses the same device token via `POST /api/v1/agent/context` and `~/.prism/settings.json` (`auto_attach`).

## Legacy CLI (developers only)

```bash
go run ./cmd/prism-agent
go run ./cmd/prism-agent context --query "how does auth work?"
```

Environment variables (legacy index daemon): `PRISM_API_URL`, `PRISM_DEVICE_TOKEN`, `PRISM_PROJECT_ID`, `PRISM_ROOT_PATH`
