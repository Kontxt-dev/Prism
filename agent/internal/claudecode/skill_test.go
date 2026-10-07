package claudecode

import (
	"os"
	"path/filepath"
	"testing"
)

func TestEnableSkillWritesFileNoPairingNeeded(t *testing.T) {
	home := useTempHome(t)
	// deliberately not calling pairForTest(t) -- the skill needs no device token

	if err := EnableSkill(); err != nil {
		t.Fatalf("EnableSkill: %v", err)
	}

	path := filepath.Join(home, ".claude", "skills", "prism-concise", "SKILL.md")
	data, err := os.ReadFile(path)
	if err != nil || len(data) == 0 {
		t.Fatalf("expected SKILL.md to be written to %s, err=%v", path, err)
	}
	if !SkillInstalled() {
		t.Error("SkillInstalled() = false after EnableSkill()")
	}
	if !SkillEnabled() {
		t.Error("SkillEnabled() = false after EnableSkill()")
	}
}

func TestDisableSkillLeavesFileTogglesOverride(t *testing.T) {
	home := useTempHome(t)

	if err := EnableSkill(); err != nil {
		t.Fatalf("EnableSkill: %v", err)
	}
	if err := DisableSkill(); err != nil {
		t.Fatalf("DisableSkill: %v", err)
	}

	path := filepath.Join(home, ".claude", "skills", "prism-concise", "SKILL.md")
	if _, err := os.Stat(path); err != nil {
		t.Fatalf("expected SKILL.md to survive DisableSkill(), got err=%v", err)
	}
	if SkillEnabled() {
		t.Error("SkillEnabled() = true after DisableSkill()")
	}
	if !SkillInstalled() {
		t.Error("SkillInstalled() = false after DisableSkill()")
	}

	if err := EnableSkill(); err != nil {
		t.Fatalf("re-EnableSkill: %v", err)
	}
	if !SkillEnabled() {
		t.Error("SkillEnabled() = false after re-EnableSkill()")
	}
	settings := readSettingsFile(t, home)
	if _, present := settings["skillOverrides"]; present {
		t.Error("expected skillOverrides key to be removed once empty, not left dangling")
	}
}

func TestDisableSkillPreservesUnrelatedOverrides(t *testing.T) {
	home := useTempHome(t)
	claudeDir := filepath.Join(home, ".claude")
	if err := os.MkdirAll(claudeDir, 0o755); err != nil {
		t.Fatal(err)
	}
	existing := `{"skillOverrides": {"some-other-skill": "off"}}`
	if err := os.WriteFile(filepath.Join(claudeDir, "settings.json"), []byte(existing), 0o644); err != nil {
		t.Fatal(err)
	}

	if err := DisableSkill(); err != nil {
		t.Fatalf("DisableSkill: %v", err)
	}

	settings := readSettingsFile(t, home)
	overrides, _ := settings["skillOverrides"].(map[string]any)
	if overrides["some-other-skill"] != "off" {
		t.Error("DisableSkill() disturbed an unrelated skillOverrides entry")
	}
	if overrides["prism-concise"] != "off" {
		t.Error("expected prism-concise to be set off")
	}
}
