package claudecode

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeClaudeJSONFile(t *testing.T, home, content string) string {
	t.Helper()
	path := filepath.Join(home, ".claude.json")
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatalf("write .claude.json: %v", err)
	}
	return path
}

func readClaudeJSONFile(t *testing.T, path string) (string, map[string]any) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read .claude.json: %v", err)
	}
	var doc map[string]any
	if err := json.Unmarshal(data, &doc); err != nil {
		t.Fatalf(".claude.json is not valid JSON after write: %v", err)
	}
	return string(data), doc
}

func TestEnableRegistersMCPAndPreservesClaudeState(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)
	path := writeClaudeJSONFile(t, home, `{
  "firstStartTime": 17269876543210123,
  "projects": {"/work/app": {"lastPrompt": "fix a&b <now>"}},
  "mcpServers": {"other": {"type": "stdio", "command": "other-server"}}
}`)

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}

	raw, doc := readClaudeJSONFile(t, path)
	if !strings.Contains(raw, "17269876543210123") {
		t.Error("large integer was not preserved byte-for-byte")
	}
	if !strings.Contains(raw, "fix a&b <now>") {
		t.Error("Claude Code's own string values were HTML-escaped")
	}
	servers := doc["mcpServers"].(map[string]any)
	if _, ok := servers["other"]; !ok {
		t.Error("unrelated MCP server was dropped")
	}
	prism, ok := servers["prism"].(map[string]any)
	if !ok {
		t.Fatalf("prism server not registered: %v", servers)
	}
	if prism["alwaysLoad"] != true {
		t.Error("prism server must set alwaysLoad, or Claude Code defers its tools behind ToolSearch")
	}
	env, _ := prism["env"].(map[string]any)
	if env == nil || env["PRISM_MCP_GENERATION"] == nil || env["PRISM_MCP_GENERATION"] == "" {
		t.Errorf("prism server must bump PRISM_MCP_GENERATION on Enable so Claude respawns MCP; env=%v", env)
	}
	args := prism["args"].([]any)
	if len(args) != 1 || !strings.HasSuffix(args[0].(string), mcpMarker) {
		t.Errorf("prism server args = %v, want the prism_mcp.py path", args)
	}
	if _, err := os.Stat(args[0].(string)); err != nil {
		t.Errorf("MCP script not written next to the hook: %v", err)
	}
	if !IsMCPRegistered() {
		t.Error("IsMCPRegistered() = false after Enable()")
	}
}

func TestEnableRefusesToOverwriteForeignPrismServer(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)
	path := writeClaudeJSONFile(t, home, `{"mcpServers": {"prism": {"command": "someone-elses-prism"}}}`)

	if err := Enable(); err == nil {
		t.Fatal("Enable should fail when a foreign server already uses the name")
	}
	raw, _ := readClaudeJSONFile(t, path)
	if !strings.Contains(raw, "someone-elses-prism") {
		t.Error("foreign prism server was overwritten")
	}
}

func TestDisableUnregistersOnlyOurServer(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)
	path := writeClaudeJSONFile(t, home, `{"mcpServers": {"other": {"command": "x"}}}`)

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}
	if err := Disable(); err != nil {
		t.Fatalf("Disable: %v", err)
	}
	_, doc := readClaudeJSONFile(t, path)
	servers := doc["mcpServers"].(map[string]any)
	if _, ok := servers["prism"]; ok {
		t.Error("prism server still registered after Disable()")
	}
	if _, ok := servers["other"]; !ok {
		t.Error("Disable() removed an unrelated server")
	}
}

func TestEnableReplacesStaleHookEntries(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)
	settingsPath := filepath.Join(home, ".claude", "settings.json")
	if err := os.MkdirAll(filepath.Dir(settingsPath), 0o755); err != nil {
		t.Fatal(err)
	}
	stale := `{"hooks": {"SessionStart": [{"matcher": "startup|resume|clear", "hooks": [{"type": "command", "command": "python3 \"/old/prism_context_hook.py\"", "timeout": 300}]}]}}`
	if err := os.WriteFile(settingsPath, []byte(stale), 0o644); err != nil {
		t.Fatal(err)
	}

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}

	settings := readSettingsFile(t, home)
	entries := settings["hooks"].(map[string]any)["SessionStart"].([]any)
	if len(entries) != 1 {
		t.Fatalf("expected the stale entry to be replaced, got %d entries", len(entries))
	}
	block := entries[0].(map[string]any)
	if !strings.Contains(block["matcher"].(string), "compact") {
		t.Errorf("SessionStart matcher = %v, want it to include compact", block["matcher"])
	}
	def := block["hooks"].([]any)[0].(map[string]any)
	if def["timeout"].(float64) != 20 || strings.Contains(def["command"].(string), "/old/") {
		t.Errorf("stale hook not replaced: %v", def)
	}
}

func TestEnableInstallsBuildSkillAndDisableTurnsItOff(t *testing.T) {
	home := useTempHome(t)
	pairForTest(t)

	if err := Enable(); err != nil {
		t.Fatalf("Enable: %v", err)
	}
	skill := filepath.Join(home, ".claude", "skills", buildSkillName, "SKILL.md")
	if data, err := os.ReadFile(skill); err != nil || !strings.Contains(string(data), "name: prism-build") {
		t.Fatalf("prism-build skill not installed: %v", err)
	}

	if err := Disable(); err != nil {
		t.Fatalf("Disable: %v", err)
	}
	settings := readSettingsFile(t, home)
	if skillOverrideState(settings, buildSkillName) != "off" {
		t.Error("Disable() did not turn prism-build off")
	}
	if _, err := os.Stat(skill); err != nil {
		t.Error("Disable() should leave the skill file in place")
	}

	if err := Enable(); err != nil {
		t.Fatalf("re-Enable: %v", err)
	}
	if skillOverrideState(readSettingsFile(t, home), buildSkillName) != "" {
		t.Error("re-Enable() did not clear the prism-build override")
	}
}
