package hooks

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestMergeHooksV1_preservesOtherHooks(t *testing.T) {
	dir := t.TempDir()
	hooksPath := filepath.Join(dir, "hooks.json")

	existing := `{
  "version": 1,
  "hooks": {
    "stop": [{ "command": "./hooks/other.sh" }]
  }
}`
	if err := os.WriteFile(hooksPath, []byte(existing), 0o644); err != nil {
		t.Fatal(err)
	}

	if err := mergeHooksV1(hooksPath, "./hooks/prism-sync.sh"); err != nil {
		t.Fatal(err)
	}

	data, err := os.ReadFile(hooksPath)
	if err != nil {
		t.Fatal(err)
	}

	var cfg hooksV1
	if err := json.Unmarshal(data, &cfg); err != nil {
		t.Fatal(err)
	}
	if cfg.Version != 1 {
		t.Fatalf("expected version 1, got %d", cfg.Version)
	}
	if len(cfg.Hooks["stop"]) != 1 || cfg.Hooks["stop"][0].Command != "./hooks/other.sh" {
		t.Fatalf("other hook missing: %+v", cfg.Hooks["stop"])
	}
	if len(cfg.Hooks["workspaceOpen"]) == 0 || !isPrismHookCommand(cfg.Hooks["workspaceOpen"][0].Command) {
		t.Fatalf("prism workspaceOpen hook missing: %+v", cfg.Hooks["workspaceOpen"])
	}
}

func TestIsInstalled_detectsV1PrismHook(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)

	cursorDir := filepath.Join(dir, ".cursor")
	if err := os.MkdirAll(cursorDir, 0o755); err != nil {
		t.Fatal(err)
	}
	cfg := hooksV1{
		Version: 1,
		Hooks: map[string][]hookCommand{
			"workspaceOpen": {{Command: "./hooks/prism-sync.ps1"}},
		},
	}
	out, _ := json.MarshalIndent(cfg, "", "  ")
	if err := os.WriteFile(filepath.Join(cursorDir, "hooks.json"), out, 0o644); err != nil {
		t.Fatal(err)
	}

	if !IsInstalled() {
		t.Fatal("expected hooks installed")
	}
}
