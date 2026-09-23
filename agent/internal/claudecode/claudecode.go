// Package claudecode installs and manages the Prism <-> Claude Code CLI
// bridge: a hook script (embedded below, kept in sync with
// extension-claude/claude-code/prism_context_hook.py) that feeds tickets and
// indexed project context into Claude Code sessions, a stdio MCP server
// (prism_mcp.py) exposing symbol-level lookups, the prism-build skill, and
// the pairing needed to authorize all of it.
package claudecode

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/prism-app/prism-agent/internal/api"
)

//go:embed assets/prism_context_hook.py
var hookScript []byte

// prism_mcp.py imports prism_context_hook.py from its own directory, so the
// two are always written side by side.
//
//go:embed assets/prism_mcp.py
var mcpScript []byte

const (
	hookMarker = "prism_context_hook.py"
	mcpMarker  = "prism_mcp.py"
)

// hookEvents is every event Enable() wires; Disable() removes the same set.
var hookEvents = []string{"SessionStart", "UserPromptSubmit", "PreCompact", "PostToolUse", "Stop"}

type Config struct {
	APIBase     string `json:"api_base"`
	DeviceToken string `json:"device_token"`
}

func prismDir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".prism")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return dir, nil
}

func tokenPath() (string, error) {
	dir, err := prismDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "claude-code-token.json"), nil
}

func ScriptPath() (string, error) {
	dir, err := prismDir()
	if err != nil {
		return "", err
	}
	hooksDir := filepath.Join(dir, "hooks")
	if err := os.MkdirAll(hooksDir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(hooksDir, hookMarker), nil
}

func claudeSettingsPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".claude")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, "settings.json"), nil
}

func LoadConfig() (Config, error) {
	path, err := tokenPath()
	if err != nil {
		return Config{}, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return Config{}, nil
		}
		return Config{}, err
	}
	var cfg Config
	if err := json.Unmarshal(data, &cfg); err != nil {
		return Config{}, err
	}
	return cfg, nil
}

func saveConfig(cfg Config) error {
	path, err := tokenPath()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

func IsPaired() bool {
	cfg, err := LoadConfig()
	return err == nil && cfg.DeviceToken != ""
}

// Pair claims a pairing code (generated on the Connections page, same code
// space the desktop agent's own pairing uses) as a "claude-code" extension
// device, and saves the resulting bearer token for the hook script to use.
func Pair(apiBase, code string) error {
	client := api.New(apiBase, "")
	resp, err := client.ClaimExtensionPairing(apiBase, api.ExtensionClaimRequest{
		Code:     code,
		Provider: "claude-code",
		Browser:  "cli",
	})
	if err != nil {
		return err
	}
	return saveConfig(Config{APIBase: apiBase, DeviceToken: resp.DeviceToken})
}

func Unpair() error {
	path, err := tokenPath()
	if err != nil {
		return err
	}
	if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
		return err
	}
	return nil
}

func pythonExecutable() string {
	if runtime.GOOS == "windows" {
		return "python"
	}
	return "python3"
}

func hookCommand(scriptPath string) string {
	return fmt.Sprintf("%s %q", pythonExecutable(), scriptPath)
}

func mcpScriptPath() (string, error) {
	hookPath, err := ScriptPath()
	if err != nil {
		return "", err
	}
	return filepath.Join(filepath.Dir(hookPath), mcpMarker), nil
}

// IsInstalled reports whether our hook command is currently wired into the
// user's global Claude Code settings.
func IsInstalled() bool {
	settings, err := readSettings()
	if err != nil {
		return false
	}
	return hasOurHook(settings, "SessionStart") || hasOurHook(settings, "UserPromptSubmit")
}

// Enable writes the hook and MCP scripts to ~/.prism/hooks, wires the hook
// events into ~/.claude/settings.json, registers the MCP server in
// ~/.claude.json and installs the prism-build skill -- without disturbing
// any other hooks, servers or settings already there. Re-running it
// replaces our entries, so upgrades pick up new matchers and timeouts.
func Enable() error {
	if !IsPaired() {
		return fmt.Errorf("pair Claude Code with Prism first")
	}
	scriptPath, err := ScriptPath()
	if err != nil {
		return err
	}
	if err := os.WriteFile(scriptPath, hookScript, 0o755); err != nil {
		return err
	}
	mcpPath, err := mcpScriptPath()
	if err != nil {
		return err
	}
	if err := os.WriteFile(mcpPath, mcpScript, 0o755); err != nil {
		return err
	}
	if err := registerMCPServer(pythonExecutable(), mcpPath); err != nil {
		return err
	}
	if err := writeSkill(buildSkillName, buildSkillFile); err != nil {
		return err
	}

	settings, err := readSettings()
	if err != nil {
		return err
	}
	for _, event := range hookEvents {
		removeHook(settings, event)
	}
	cmd := hookCommand(scriptPath)
	// Claude Code discards a hook's entire output when it times out, so each
	// timeout sits just above the script's own budget for that event: the
	// script gives up and fails open first. SessionStart fetches the branch's
	// ticket (12s budget); UserPromptSubmit blocks the user's turn, so its
	// retrieval gets 4s and a ticket named in the prompt 6s.
	addHook(settings, "SessionStart", "startup|resume|clear|compact", cmd, 20)
	addHook(settings, "UserPromptSubmit", "", cmd, 15)
	// Saves ticket, files changed and recent requests before compaction, for
	// SessionStart(compact) to re-inject. Local work plus one 5s POST.
	addHook(settings, "PreCompact", "", cmd, 15)
	// Reports back which injected files actually got read -- a relevance
	// signal captured for future ranking work, see run_hook's PostToolUse
	// branch and GPTIntegrationService.record_context_feedback. Short
	// timeout: this is a small best-effort POST, and a synchronous hook
	// blocks progress until it returns, so a hang here shouldn't cost the
	// user real time waiting after every file read.
	addHook(settings, "PostToolUse", "Read", cmd, 15)
	// Reports token usage + model for the turn, derived by the script from
	// the transcript file -- Claude Code hooks never expose cost or usage
	// directly. Short timeout: local file read plus one small POST.
	addHook(settings, "Stop", "", cmd, 30)
	removeSkillOverride(settings, buildSkillName)
	return writeSettings(settings)
}

// Disable removes our hook entries and MCP server registration and turns
// prism-build off, leaving every other hook, server and setting intact. The
// scripts and skill file are left in place (harmless, and Enable() just
// overwrites them again).
func Disable() error {
	if err := unregisterMCPServer(); err != nil {
		return err
	}
	settings, err := readSettings()
	if err != nil {
		return err
	}
	for _, event := range hookEvents {
		removeHook(settings, event)
	}
	if skillFileExists(buildSkillName) {
		setSkillOverride(settings, buildSkillName, "off")
	}
	return writeSettings(settings)
}

func readSettings() (map[string]any, error) {
	path, err := claudeSettingsPath()
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return map[string]any{}, nil
		}
		return nil, err
	}
	if len(data) == 0 {
		return map[string]any{}, nil
	}
	var settings map[string]any
	if err := json.Unmarshal(data, &settings); err != nil {
		return nil, fmt.Errorf("~/.claude/settings.json is not valid JSON: %w", err)
	}
	if settings == nil {
		settings = map[string]any{}
	}
	return settings, nil
}

func writeSettings(settings map[string]any) error {
	path, err := claudeSettingsPath()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(settings, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o644)
}

func hooksMap(settings map[string]any) map[string]any {
	hooks, ok := settings["hooks"].(map[string]any)
	if !ok {
		hooks = map[string]any{}
		settings["hooks"] = hooks
	}
	return hooks
}

func hasOurHook(settings map[string]any, event string) bool {
	hooks := hooksMap(settings)
	entries, _ := hooks[event].([]any)
	for _, entry := range entries {
		block, ok := entry.(map[string]any)
		if !ok {
			continue
		}
		hookList, _ := block["hooks"].([]any)
		for _, h := range hookList {
			def, ok := h.(map[string]any)
			if !ok {
				continue
			}
			if cmd, _ := def["command"].(string); containsMarker(cmd) {
				return true
			}
		}
	}
	return false
}

func addHook(settings map[string]any, event, matcher, command string, timeoutSeconds int) {
	if hasOurHook(settings, event) {
		return
	}
	hooks := hooksMap(settings)
	entries, _ := hooks[event].([]any)
	hookDef := map[string]any{"type": "command", "command": command}
	if timeoutSeconds > 0 {
		hookDef["timeout"] = timeoutSeconds
	}
	block := map[string]any{"hooks": []any{hookDef}}
	if matcher != "" {
		block["matcher"] = matcher
	}
	hooks[event] = append(entries, block)
}

func removeHook(settings map[string]any, event string) {
	hooks := hooksMap(settings)
	entries, _ := hooks[event].([]any)
	if entries == nil {
		return
	}
	kept := make([]any, 0, len(entries))
	for _, entry := range entries {
		block, ok := entry.(map[string]any)
		if !ok {
			kept = append(kept, entry)
			continue
		}
		hookList, _ := block["hooks"].([]any)
		remaining := make([]any, 0, len(hookList))
		for _, h := range hookList {
			def, ok := h.(map[string]any)
			if !ok {
				remaining = append(remaining, h)
				continue
			}
			cmd, _ := def["command"].(string)
			if containsMarker(cmd) {
				continue
			}
			remaining = append(remaining, h)
		}
		if len(remaining) == 0 {
			continue // this block was ours alone — drop it entirely
		}
		block["hooks"] = remaining
		kept = append(kept, block)
	}
	if len(kept) == 0 {
		delete(hooks, event)
	} else {
		hooks[event] = kept
	}
}

func containsMarker(command string) bool {
	return strings.Contains(command, hookMarker)
}
