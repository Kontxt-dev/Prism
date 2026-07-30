package integrations

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestIsPrismHookCommand(t *testing.T) {
	t.Parallel()
	if !isPrismHookCommand(`node "C:\Users\x\.prism\hooks\prism-inject.js"`) {
		t.Fatal("expected prism hook")
	}
	if !isPrismHookCommand(`node /home/u/.prism/hooks/cursor-pretool.js`) {
		t.Fatal("expected prism hook unix")
	}
	if isPrismHookCommand(`node ./my-other-hook.js`) {
		t.Fatal("should not match unrelated")
	}
}

func TestUpsertAndRemoveClaudePrismHooks(t *testing.T) {
	dir := t.TempDir()
	settings := filepath.Join(dir, "settings.json")
	// Seed with an unrelated hook.
	seed := map[string]any{
		"hooks": map[string]any{
			"UserPromptSubmit": []any{
				map[string]any{
					"hooks": []map[string]any{
						{"type": "command", "command": "node /other/hook.js"},
					},
				},
			},
		},
	}
	raw, _ := json.MarshalIndent(seed, "", "  ")
	if err := os.WriteFile(settings, raw, 0o644); err != nil {
		t.Fatal(err)
	}

	inject := filepath.Join(dir, ".prism", "hooks", "prism-inject.js")
	pre := filepath.Join(dir, ".prism", "hooks", "prism-pretool.js")
	sess := filepath.Join(dir, ".prism", "hooks", "prism-session.js")
	_ = os.MkdirAll(filepath.Dir(inject), 0o755)
	_ = os.WriteFile(inject, []byte("//"), 0o755)
	_ = os.WriteFile(pre, []byte("//"), 0o755)
	_ = os.WriteFile(sess, []byte("//"), 0o755)

	if err := upsertClaudePrismHooks(settings, inject, pre, sess); err != nil {
		t.Fatal(err)
	}

	data, _ := os.ReadFile(settings)
	var root map[string]any
	_ = json.Unmarshal(data, &root)
	hooks := root["hooks"].(map[string]any)
	ups := hooks["UserPromptSubmit"].([]any)
	if len(ups) != 2 {
		t.Fatalf("UserPromptSubmit len=%d want 2 (other + prism)", len(ups))
	}
	if _, ok := hooks["PreToolUse"]; !ok {
		t.Fatal("missing PreToolUse")
	}
	if _, ok := hooks["SessionStart"]; !ok {
		t.Fatal("missing SessionStart")
	}

	if err := removeClaudePrismHooks(settings); err != nil {
		t.Fatal(err)
	}
	data, _ = os.ReadFile(settings)
	_ = json.Unmarshal(data, &root)
	hooks = root["hooks"].(map[string]any)
	ups = hooks["UserPromptSubmit"].([]any)
	if len(ups) != 1 {
		t.Fatalf("after remove UserPromptSubmit len=%d want 1", len(ups))
	}
	if _, ok := hooks["PreToolUse"]; ok {
		t.Fatal("PreToolUse should be gone")
	}
}

func TestUpsertAndRemoveCursorHooks(t *testing.T) {
	dir := t.TempDir()
	hooksJSON := filepath.Join(dir, "hooks.json")
	seed := map[string]any{
		"version": 1,
		"hooks": map[string]any{
			"stop": []any{map[string]any{"command": "echo stop"}},
		},
	}
	raw, _ := json.MarshalIndent(seed, "", "  ")
	_ = os.WriteFile(hooksJSON, raw, 0o644)

	before := filepath.Join(dir, ".prism", "hooks", "cursor-before-submit.js")
	pre := filepath.Join(dir, ".prism", "hooks", "cursor-pretool.js")
	_ = os.MkdirAll(filepath.Dir(before), 0o755)
	_ = os.WriteFile(before, []byte("//"), 0o755)
	_ = os.WriteFile(pre, []byte("//"), 0o755)

	if err := upsertCursorHooks(hooksJSON, before, pre); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(hooksJSON)
	var root map[string]any
	_ = json.Unmarshal(data, &root)
	hooks := root["hooks"].(map[string]any)
	if _, ok := hooks["stop"]; !ok {
		t.Fatal("unrelated stop hook wiped")
	}
	if len(hooks["beforeSubmitPrompt"].([]any)) != 1 {
		t.Fatal("missing beforeSubmitPrompt")
	}

	if err := removeCursorPrismHooks(hooksJSON); err != nil {
		t.Fatal(err)
	}
	data, _ = os.ReadFile(hooksJSON)
	_ = json.Unmarshal(data, &root)
	hooks = root["hooks"].(map[string]any)
	if _, ok := hooks["beforeSubmitPrompt"]; ok {
		t.Fatal("beforeSubmitPrompt should be removed")
	}
	if _, ok := hooks["stop"]; !ok {
		t.Fatal("stop should remain")
	}
}
