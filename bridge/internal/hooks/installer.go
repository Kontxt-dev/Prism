// Package hooks installs Cursor user-level hooks that notify the Bridge when
// a workspace is opened or a file is saved.
//
// Cursor's hooks system reads ~/.cursor/hooks.json and runs shell scripts for
// specific events.  We write a small shell script that calls the Bridge's
// local /v1/notify endpoint with the workspace path.
package hooks

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
)

// hooksJSON is the structure of ~/.cursor/hooks.json
type hooksJSON struct {
	Hooks []hookEntry `json:"hooks"`
}

type hookEntry struct {
	ID      string   `json:"id"`
	Event   string   `json:"event"`
	Command []string `json:"command"`
}

const (
	scriptName = "prism-sync.sh"
	hookID     = "prism-workspace-sync"
)

// Install writes ~/.cursor/hooks.json and the sync shell script.
// bridgePort is the local Bridge API port (default 3737).
func Install(bridgePort int) error {
	if runtime.GOOS == "windows" {
		return installWindows(bridgePort)
	}
	return installUnix(bridgePort)
}

func installUnix(bridgePort int) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return fmt.Errorf("home dir: %w", err)
	}

	// 1. Write the sync script
	scriptDir := filepath.Join(home, ".cursor", "hooks")
	if err := os.MkdirAll(scriptDir, 0o755); err != nil {
		return fmt.Errorf("mkdir hooks: %w", err)
	}
	scriptPath := filepath.Join(scriptDir, scriptName)
	script := buildSyncScript(bridgePort)
	if err := os.WriteFile(scriptPath, []byte(script), 0o755); err != nil {
		return fmt.Errorf("write sync script: %w", err)
	}

	// 2. Merge entry into hooks.json
	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	return mergeHooksJSON(hooksPath, scriptPath)
}

func installWindows(bridgePort int) error {
	// On Windows write a .bat wrapper; Cursor picks it up the same way
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	scriptDir := filepath.Join(home, ".cursor", "hooks")
	if err := os.MkdirAll(scriptDir, 0o755); err != nil {
		return err
	}
	scriptPath := filepath.Join(scriptDir, "prism-sync.bat")
	script := fmt.Sprintf("@echo off\ncurl -s -X POST http://127.0.0.1:%d/v1/notify -H \"Content-Type: application/json\" -d \"{\\\"workspace\\\":\\\"%%CURSOR_WORKSPACE_PATH%%\\\",\\\"event\\\":\\\"%%CURSOR_EVENT%%\\\"}\"\r\n", bridgePort)
	if err := os.WriteFile(scriptPath, []byte(script), 0o644); err != nil {
		return err
	}
	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	return mergeHooksJSON(hooksPath, scriptPath)
}

func buildSyncScript(port int) string {
	return fmt.Sprintf(`#!/usr/bin/env bash
# Prism Bridge workspace sync — auto-generated, do not edit manually.
# Called by Cursor on sessionStart / afterFileSave events.

BRIDGE_URL="http://127.0.0.1:%d/v1/notify"
WORKSPACE="${CURSOR_WORKSPACE_PATH:-$PWD}"
EVENT="${CURSOR_EVENT:-sessionStart}"

# Cursor hooks pass JSON on stdin with file_path, workspace_roots, etc.
STDIN_JSON=""
if [ ! -t 0 ]; then
  STDIN_JSON=$(cat 2>/dev/null || echo "")
fi

FILE_PATH=""
if [ -n "$STDIN_JSON" ]; then
  if command -v jq &>/dev/null; then
    FILE_PATH=$(echo "$STDIN_JSON" | jq -r '.file_path // .path // empty' 2>/dev/null)
    WS_FROM_STDIN=$(echo "$STDIN_JSON" | jq -r '.workspace_roots[0] // .workspace // empty' 2>/dev/null)
    if [ -n "$WS_FROM_STDIN" ] && [ "$WS_FROM_STDIN" != "null" ]; then
      WORKSPACE="$WS_FROM_STDIN"
    fi
  fi
fi

# Map Cursor hook event names to our event types
case "$EVENT" in
  sessionStart|workspace_opened) BRIDGE_EVENT="workspace_opened" ;;
  afterFileSave|afterFileEdit|file_changed) BRIDGE_EVENT="file_changed" ;;
  *) BRIDGE_EVENT="workspace_opened" ;;
esac

PAYLOAD="{\"workspace\":\"$WORKSPACE\",\"event\":\"$BRIDGE_EVENT\""
if [ -n "$FILE_PATH" ] && [ "$FILE_PATH" != "null" ]; then
  PAYLOAD="${PAYLOAD},\"path\":\"$FILE_PATH\""
fi
PAYLOAD="${PAYLOAD}}"

curl -s --max-time 3 -X POST "$BRIDGE_URL" \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  > /dev/null 2>&1 || true
`, port)
}

func mergeHooksJSON(hooksPath, scriptPath string) error {
	var h hooksJSON

	data, err := os.ReadFile(hooksPath)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return fmt.Errorf("read hooks.json: %w", err)
	}
	if len(data) > 0 {
		_ = json.Unmarshal(data, &h)
	}

	// Remove existing prism entries
	filtered := h.Hooks[:0]
	for _, hook := range h.Hooks {
		if !isPrismHook(hook.ID) {
			filtered = append(filtered, hook)
		}
	}

	// Add new entries for workspace + file change events
	filtered = append(filtered,
		hookEntry{
			ID:      hookID + "-session",
			Event:   "sessionStart",
			Command: []string{scriptPath},
		},
		hookEntry{
			ID:      hookID + "-file-save",
			Event:   "afterFileSave",
			Command: []string{scriptPath},
		},
		hookEntry{
			ID:      hookID + "-file-edit",
			Event:   "afterFileEdit",
			Command: []string{scriptPath},
		},
	)
	h.Hooks = filtered

	out, err := json.MarshalIndent(h, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(hooksPath, out, 0o644)
}

// Uninstall removes Prism hook entries and generated sync scripts.
func Uninstall() error {
	home, err := os.UserHomeDir()
	if err != nil {
		return fmt.Errorf("home dir: %w", err)
	}

	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	if data, err := os.ReadFile(hooksPath); err == nil && len(data) > 0 {
		var h hooksJSON
		if err := json.Unmarshal(data, &h); err == nil {
			filtered := h.Hooks[:0]
			for _, hook := range h.Hooks {
				if !isPrismHook(hook.ID) {
					filtered = append(filtered, hook)
				}
			}
			h.Hooks = filtered
			out, err := json.MarshalIndent(h, "", "  ")
			if err == nil {
				_ = os.WriteFile(hooksPath, out, 0o644)
			}
		}
	}

	_ = os.Remove(filepath.Join(home, ".cursor", "hooks", scriptName))
	_ = os.Remove(filepath.Join(home, ".cursor", "hooks", "prism-sync.bat"))
	return nil
}

func isPrismHook(id string) bool {
	return id == hookID ||
		id == hookID+"-session" ||
		id == hookID+"-file-save" ||
		id == hookID+"-file-edit"
}

// IsInstalled returns true if the Prism sync hook is present in hooks.json.
func IsInstalled() bool {
	home, err := os.UserHomeDir()
	if err != nil {
		return false
	}
	hooksPath := filepath.Join(home, ".cursor", "hooks.json")
	data, err := os.ReadFile(hooksPath)
	if err != nil {
		return false
	}
	var h hooksJSON
	if err := json.Unmarshal(data, &h); err != nil {
		return false
	}
	for _, hook := range h.Hooks {
		if isPrismHook(hook.ID) {
			return true
		}
	}
	return false
}
