# Prism Agent — Desktop App

Prism Agent is a cross-platform desktop application that connects your computer to Prism with a few clicks — no terminal required.

## For users

1. Download **Prism Agent** for your OS (Windows `.exe`, macOS `.app`, Linux binary).
2. Open the app and enter the **pairing code** shown in Prism web → Projects → **Connect your computer**.
3. Keep the app running in the background.
4. In Prism web, pick a repository from your computer and click **Index**.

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
```

Output: `agent/build/bin/PrismAgent.exe` (Windows) or platform equivalent.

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

## Legacy CLI (developers only)

```bash
go run ./cmd/prism-agent
```

Environment variables: `PRISM_API_URL`, `PRISM_DEVICE_TOKEN`, `PRISM_PROJECT_ID`, `PRISM_ROOT_PATH`
