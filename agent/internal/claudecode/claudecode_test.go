package claudecode

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// useTempHome points os.UserHomeDir() at a fresh temp dir for the duration
// of the test, so Enable/Disable never touch the real ~/.claude or ~/.prism.
func useTempHome(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)
	return dir
}

func pairForTest(t *testing.T) {
	t.Helper()
	if err := saveConfig(Config{APIBase: "http://localhost:8000", DeviceToken: "test-token"}); err != nil {
		t.Fatalf("saveConfig: %v", err)
	}
}

func readSettingsFile(t *testing.T, home string) map[string]any {
	t.Helper()
	path := filepath.Join(home, ".claude", "settings.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read settings.json: %v", err)
	}
	var settings map[string]any
	if err := json.Unmarshal(data, &settings); err != nil {
		t.Fatalf("settings.json is not valid JSON: %v", err)
	}
	return settings
}

func hookCommands(t *testing.T, settings map[string]any, event string) []string {
	t.Helper()
	hooks, _ := settings["hooks"].(map[string]any)
	entries, _ := hooks[event].([]any)
	var commands []string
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
			cmd, _ := def["command"].(string)
			commands = append(commands, cmd)
		}
	}
	return commands
}

func TestEnableRequiresPairing(t *testing.T) {
	useTempHome(t)
	if err := Enable(); err == nil {
		t.Fatal("expected Enable() to fail before pairing")
	}
}

func TestEnableWritesScriptAndSettings(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}

	scriptPath, err := ScriptPath()
	if err != nil {
		t.Fatalf("ScriptPath: %v", err)
	}
	if data, err := os.ReadFile(scriptPath); err != nil || len(data) == 0 {
		t.Fatalf("expected hook script to be written to %s, err=%v", scriptPath, err)
	}

	settings := readSettingsFile(t, home)
	for _, event := range []string{"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"} {
		cmds := hookCommands(t, settings, event)
		if len(cmds) != 1 || !containsMarker(cmds[0]) {
			t.Errorf("%s: expected exactly one prism hook command, got %v", event, cmds)
		}
	}
	if !IsInstalled() {
		t.Error("IsInstalled() = false after Enable()")
	}
}

func TestEnableIsIdempotent(t *testing.T) {
	useTempHome(t)
	pairForTest(t)

	if err := Enable(); err != nil {
		t.Fatalf("first Enable: %v", err)
	}
	if err := Enable(); err != nil {
		t.Fatalf("second Enable: %v", err)
	}

	settings, err := readSettings()
	if err != nil {
		t.Fatalf("readSettings: %v", err)
	}
	for _, event := range []string{"SessionStart", "UserPromptSubmit"} {
		cmds := hookCommands(t, settings, event)
		if len(cmds) != 1 {
			t.Errorf("%s: expected 1 entry after double Enable, got %d: %v", event, len(cmds), cmds)
		}
	}
}

func TestEnablePreservesUnrelatedHooks(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)

	// Simulate a pre-existing ~/.claude/settings.json with the user's own
	// hooks already configured, before Prism ever touches it.
	claudeDir := filepath.Join(home, ".claude")
	if err := os.MkdirAll(claudeDir, 0o755); err != nil {
		t.Fatal(err)
	}
	existing := map[string]any{
		"theme": "dark",
		"hooks": map[string]any{
			"SessionStart": []any{
				map[string]any{
					"matcher": "startup",
					"hooks": []any{
						map[string]any{"type": "command", "command": "echo my-other-tool"},
					},
				},
			},
			"PreToolUse": []any{
				map[string]any{
					"matcher": "Bash",
					"hooks": []any{
						map[string]any{"type": "command", "command": "echo guard"},
					},
				},
			},
		},
	}
	data, _ := json.MarshalIndent(existing, "", "  ")
	if err := os.WriteFile(filepath.Join(claudeDir, "settings.json"), data, 0o644); err != nil {
		t.Fatal(err)
	}

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}

	settings := readSettingsFile(t, home)
	if settings["theme"] != "dark" {
		t.Error("Enable() lost an unrelated top-level setting")
	}
	sessionCmds := hookCommands(t, settings, "SessionStart")
	if len(sessionCmds) != 2 {
		t.Fatalf("expected the pre-existing SessionStart hook plus ours, got %v", sessionCmds)
	}
	preToolCmds := hookCommands(t, settings, "PreToolUse")
	if len(preToolCmds) != 1 || preToolCmds[0] != "echo guard" {
		t.Errorf("Enable() disturbed an unrelated hook event: %v", preToolCmds)
	}
}

func TestDisableRemovesOnlyOurHook(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)

	claudeDir := filepath.Join(home, ".claude")
	if err := os.MkdirAll(claudeDir, 0o755); err != nil {
		t.Fatal(err)
	}
	existing := map[string]any{
		"hooks": map[string]any{
			"SessionStart": []any{
				map[string]any{
					"matcher": "startup",
					"hooks": []any{
						map[string]any{"type": "command", "command": "echo my-other-tool"},
					},
				},
			},
		},
	}
	data, _ := json.MarshalIndent(existing, "", "  ")
	if err := os.WriteFile(filepath.Join(claudeDir, "settings.json"), data, 0o644); err != nil {
		t.Fatal(err)
	}

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}
	if err := Disable(); err != nil {
		t.Fatalf("Disable: %v", err)
	}

	settings := readSettingsFile(t, home)
	sessionCmds := hookCommands(t, settings, "SessionStart")
	if len(sessionCmds) != 1 || sessionCmds[0] != "echo my-other-tool" {
		t.Fatalf("expected only the pre-existing hook to survive Disable(), got %v", sessionCmds)
	}
	if IsInstalled() {
		t.Error("IsInstalled() = true after Disable()")
	}

	// UserPromptSubmit and PostToolUse had only our hook — their blocks, and
	// the keys themselves, should be gone entirely rather than left as an
	// empty array.
	hooks, _ := settings["hooks"].(map[string]any)
	for _, event := range []string{"UserPromptSubmit", "PostToolUse", "Stop"} {
		if _, present := hooks[event]; present {
			t.Errorf("expected %s key to be removed once empty, not left dangling", event)
		}
	}
}
