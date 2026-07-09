// Package hooks installs Cursor user-level hooks that notify the Bridge when
// a workspace is opened or files change.
//
// Cursor hooks v1 reads ~/.cursor/hooks.json with {"version":1,"hooks":{...}}.
// Command hooks receive JSON on stdin including workspace_roots.
package hooks

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/prism-app/prism-bridge/internal/logging"
)

const (
	hookScriptUnix    = "prism-sync.sh"
	hookScriptWindows = "prism-sync.ps1"
	prismCommandToken = "prism-sync"
)

type hooksV1 struct {
	Version int                       `json:"version"`
	Hooks   map[string][]hookCommand  `json:"hooks"`
}

type hookCommand struct {
	Command string `json:"command"`
}

// prismHookEvents — Cursor hooks that notify the Bridge daemon.
// workspaceOpen fires on folder open/change (app lifecycle, no agent session).
// beforeReadFile / beforeTabFileRead proxy "active file" for synthesis hot cache.
var prismHookEvents = []string{
	"workspaceOpen",
	"afterFileEdit",
	"afterTabFileEdit",
	"afterFileSave",
	"beforeReadFile",
	"beforeTabFileRead",
}

// Install writes ~/.cursor/hooks.json and the sync script for the current OS.
func Install(bridgePort int) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return fmt.Errorf("home dir: %w", err)
	}

	scriptDir := filepath.Join(home, ".cursor", "hooks")
	if err := os.MkdirAll(scriptDir, 0o755); err != nil {
		return fmt.Errorf("mkdir hooks: %w", err)
	}

	var scriptName, scriptBody, hookCommandPath string
	if runtime.GOOS == "windows" {
		scriptName = hookScriptWindows
		scriptBody = buildWindowsSyncScript(bridgePort)
		hookCommandPath = `./hooks/` + hookScriptWindows
	} else {
		scriptName = hookScriptUnix
		scriptBody = buildUnixSyncScript(bridgePort)
		hookCommandPath = `./hooks/` + hookScriptUnix
	}

	scriptPath := filepath.Join(scriptDir, scriptName)
	mode := os.FileMode(0o755)
	if runtime.GOOS == "windows" {
		mode = 0o644
	}
	if err := os.WriteFile(scriptPath, []byte(scriptBody), mode); err != nil {
		return fmt.Errorf("write sync script: %w", err)
	}

	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	return mergeHooksV1(hooksPath, hookCommandPath)
}

func buildUnixSyncScript(port int) string {
	hookLog := logging.HookLogPath()
	return fmt.Sprintf(`#!/usr/bin/env bash
# Prism Bridge workspace sync — auto-generated, do not edit manually.
set -euo pipefail

BRIDGE_URL="http://127.0.0.1:%d/v1/notify"
HOOK_LOG="%s"
STDIN_JSON="$(cat 2>/dev/null || true)"

log_hook() {
  mkdir -p "$(dirname "$HOOK_LOG")"
  printf '%%s %%s\n' "$(date -u '+%%Y-%%m-%%d %%H:%%M:%%S')" "$1" >> "$HOOK_LOG"
}

if [ -z "$STDIN_JSON" ]; then
  log_hook "hook: empty stdin — skipped"
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
  log_hook "hook: python3 missing — cannot parse Cursor hook JSON"
  exit 0
fi

PAYLOAD="$(printf '%%s' "$STDIN_JSON" | python3 -c '
import json, sys
d = json.load(sys.stdin)
roots = d.get("workspace_roots") or []
workspace = roots[0] if roots else d.get("cwd") or ""
if not workspace:
    sys.exit(0)
hook = d.get("hook_event_name") or "workspaceOpen"
if hook in ("workspaceOpen",):
    event = "workspace_opened"
elif hook in ("afterFileEdit", "afterTabFileEdit", "afterFileSave"):
    event = "file_changed"
elif hook in ("beforeReadFile", "beforeTabFileRead"):
    event = "file_opened"
else:
    event = "workspace_opened"
body = {"workspace": workspace, "event": event, "hook": hook, "source": "cursor_live"}
fp = d.get("file_path") or d.get("path")
if fp:
    body["path"] = fp
print(json.dumps(body))
' 2>/dev/null || true)"

if [ -z "$PAYLOAD" ]; then
  log_hook "hook: parse failed — skipped"
  exit 0
fi

log_hook "hook: firing payload=$PAYLOAD"

if ! command -v curl >/dev/null 2>&1; then
  log_hook "hook: curl missing — event not delivered to bridge"
  exit 0
fi

HTTP_CODE="$(curl -s --max-time 3 -o /dev/null -w "%%{http_code}" -X POST "$BRIDGE_URL" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" 2>/dev/null || echo "000")"
log_hook "hook: bridge response http=$HTTP_CODE"
`, port, hookLog)
}

func buildWindowsSyncScript(port int) string {
	return fmt.Sprintf(`# Prism Bridge workspace sync — auto-generated, do not edit manually.
$ErrorActionPreference = 'SilentlyContinue'
$HookLog = Join-Path $env:USERPROFILE '.prism\logs\cursor-hooks.log'

function Write-HookLog([string]$Message) {
    $dir = Split-Path -Parent $HookLog
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $line = ('{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    Add-Content -Path $HookLog -Value $line
}

$raw = [Console]::In.ReadToEnd()
if ([string]::IsNullOrWhiteSpace($raw)) {
    Write-HookLog 'hook: empty stdin — skipped'
    exit 0
}

try {
    $input = $raw | ConvertFrom-Json
} catch {
    Write-HookLog 'hook: JSON parse failed — skipped'
    exit 0
}

$workspace = $null
if ($input.workspace_roots -and $input.workspace_roots.Count -gt 0) {
    $workspace = [string]$input.workspace_roots[0]
} elseif ($input.cwd) {
    $workspace = [string]$input.cwd
}
if ([string]::IsNullOrWhiteSpace($workspace)) {
    Write-HookLog 'hook: no workspace in payload — skipped'
    exit 0
}

$hookEvent = [string]$input.hook_event_name
if ([string]::IsNullOrWhiteSpace($hookEvent)) { $hookEvent = 'workspaceOpen' }

switch -Regex ($hookEvent) {
    '^workspaceOpen$' { $bridgeEvent = 'workspace_opened' }
    '^(afterFileEdit|afterTabFileEdit|afterFileSave)$' { $bridgeEvent = 'file_changed' }
    '^(beforeReadFile|beforeTabFileRead)$' { $bridgeEvent = 'file_opened' }
    default { $bridgeEvent = 'workspace_opened' }
}

$body = @{
    workspace = $workspace
    event     = $bridgeEvent
    hook      = $hookEvent
    source    = 'cursor_live'
}
$filePath = [string]$input.file_path
if ([string]::IsNullOrWhiteSpace($filePath)) { $filePath = [string]$input.path }
if (-not [string]::IsNullOrWhiteSpace($filePath)) {
    $body.path = $filePath
}

$json = $body | ConvertTo-Json -Compress
Write-HookLog ("hook: firing hook=$hookEvent event=$bridgeEvent workspace=$workspace path=$filePath")

try {
    Invoke-RestMethod -Uri 'http://127.0.0.1:%d/v1/notify' -Method Post -ContentType 'application/json' -Body $json -TimeoutSec 3 | Out-Null
    Write-HookLog 'hook: bridge accepted'
} catch {
    Write-HookLog ("hook: bridge error — $($_.Exception.Message)")
}
`, port)
}

func mergeHooksV1(hooksPath, hookCommandPath string) error {
	cfg := hooksV1{
		Version: 1,
		Hooks:   map[string][]hookCommand{},
	}

	data, err := os.ReadFile(hooksPath)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return fmt.Errorf("read hooks.json: %w", err)
	}
	if len(data) > 0 {
		if err := json.Unmarshal(data, &cfg); err != nil || cfg.Version != 1 || cfg.Hooks == nil {
			cfg = hooksV1{Version: 1, Hooks: map[string][]hookCommand{}}
		}
	}

	for event, entries := range cfg.Hooks {
		filtered := entries[:0]
		for _, entry := range entries {
			if !isPrismHookCommand(entry.Command) {
				filtered = append(filtered, entry)
			}
		}
		if len(filtered) == 0 {
			delete(cfg.Hooks, event)
		} else {
			cfg.Hooks[event] = filtered
		}
	}

	prismEntry := hookCommand{Command: hookCommandPath}
	for _, event := range prismHookEvents {
		cfg.Hooks[event] = append([]hookCommand{prismEntry}, cfg.Hooks[event]...)
	}

	out, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(hooksPath, out, 0o644)
}

func isPrismHookCommand(command string) bool {
	return strings.Contains(command, prismCommandToken)
}

// Uninstall removes Prism hook entries and generated sync scripts.
func Uninstall() error {
	home, err := os.UserHomeDir()
	if err != nil {
		return fmt.Errorf("home dir: %w", err)
	}

	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	if data, err := os.ReadFile(hooksPath); err == nil && len(data) > 0 {
		var cfg hooksV1
		if err := json.Unmarshal(data, &cfg); err == nil && cfg.Version == 1 && cfg.Hooks != nil {
			for event, entries := range cfg.Hooks {
				filtered := entries[:0]
				for _, entry := range entries {
					if !isPrismHookCommand(entry.Command) {
						filtered = append(filtered, entry)
					}
				}
				if len(filtered) == 0 {
					delete(cfg.Hooks, event)
				} else {
					cfg.Hooks[event] = filtered
				}
			}
			out, err := json.MarshalIndent(cfg, "", "  ")
			if err == nil {
				_ = os.WriteFile(hooksPath, out, 0o644)
			}
		}
	}

	_ = os.Remove(filepath.Join(home, ".cursor", "hooks", hookScriptUnix))
	_ = os.Remove(filepath.Join(home, ".cursor", "hooks", hookScriptWindows))
	return nil
}

// IsInstalled returns true if Prism sync hooks are present in hooks.json v1.
func IsInstalled() bool {
	home, err := os.UserHomeDir()
	if err != nil {
		return false
	}
	data, err := os.ReadFile(filepath.Join(home, ".cursor", "hooks.json"))
	if err != nil {
		return false
	}
	var cfg hooksV1
	if err := json.Unmarshal(data, &cfg); err != nil || cfg.Version != 1 || cfg.Hooks == nil {
		return false
	}
	for _, entries := range cfg.Hooks {
		for _, entry := range entries {
			if isPrismHookCommand(entry.Command) {
				return true
			}
		}
	}
	return false
}

// NotifyURL returns the local bridge notify endpoint.
func NotifyURL(port int) string {
	if port == 0 {
		port = 3737
	}
	return fmt.Sprintf("http://127.0.0.1:%d/v1/notify", port)
}
