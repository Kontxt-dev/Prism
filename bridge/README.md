# Prism Bridge

**Host-only daemon** (`prism-bridge`) that connects Cursor to the Prism API. Never runs inside Docker.

See also: [CODEBASE_INDEXING.md](../docs/CODEBASE_INDEXING.md) (remote indexing), [BACKEND_FEATURES.md](../docs/BACKEND_FEATURES.md) F20.

## Responsibilities

| Capability | Package |
|------------|---------|
| Pairing with web UI | `internal/pair` |
| Local HTTP server `:3737` | `internal/localserver` |
| Workspace sync (UI / MCP / watcher) | `internal/daemon` |
| Event delivery to API | `internal/api` |
| File watcher | `internal/watcher` |
| Local codebase scan | `internal/codescan` |
| Remote index batch push | `internal/remotindex` |
| MCP config writer | `internal/mcp` |

## Remote indexing (why it exists)

When the API runs in Docker or on another machine, it cannot read your local project files. The Bridge:

1. Receives `index_request` from `POST /bridge/events` or heartbeat.
2. Scans the host path with `codescan.ScanDirectory`.
3. Uploads batches to `POST /api/v1/bridge/index/push`.
4. Pushes incremental deltas on file save via `PushChangesForWorkspace`.

## Build & install

```bash
./scripts/build-bridge.sh
# or
cd bridge && make install-dev
```

Binary listens on `127.0.0.1:3737`. Installed to `~/.prism/bin/prism-bridge` by the web installer.

## Event types → API

| Event | Effect on backend |
|-------|-------------------|
| `workspace_opened` | Register project path, start structural scan |
| `file_changed` | Incremental index (local or remote push) |
| `git_commit` | Full rescan |
| `file_opened` / `selection_shared` | Logged to `project_events` |
