package claudecode

import (
	_ "embed"
	"os"
	"path/filepath"
)

// prism-concise is just one SKILL.md with no hooks/commands/MCP servers, so
// it doesn't need the plugin/marketplace machinery the manual `claude
// plugin marketplace add` / `claude plugin install` flow requires (whose
// on-disk cache format -- ~/.claude/plugins/installed_plugins.json etc. --
// is undocumented and not safe to hand-write). Claude Code's personal
// skills directory (~/.claude/skills/<name>/SKILL.md) is auto-discovered
// and auto-enabled with zero settings.json registration, so installing is
// just writing the file; disabling uses the documented `skillOverrides`
// settings key rather than deleting it, the same "leave it, toggle the
// wiring" shape Enable()/Disable() already use for hooks.
//
//go:embed assets/skills/prism-concise/SKILL.md
var skillFile []byte

const skillName = "prism-concise"

func skillPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".claude", "skills", skillName)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, "SKILL.md"), nil
}

// SkillInstalled reports whether prism-concise's SKILL.md has been written
// to the personal skills directory.
func SkillInstalled() bool {
	path, err := skillPath()
	if err != nil {
		return false
	}
	_, err = os.Stat(path)
	return err == nil
}

// SkillEnabled reports whether prism-concise is active -- true unless it's
// been explicitly turned off via skillOverrides.
func SkillEnabled() bool {
	settings, err := readSettings()
	if err != nil {
		return true
	}
	return skillOverrideState(settings) != "off"
}

// EnableSkill writes the embedded SKILL.md to the personal skills directory
// and clears any prior skillOverrides entry turning it off.
func EnableSkill() error {
	path, err := skillPath()
	if err != nil {
		return err
	}
	if err := os.WriteFile(path, skillFile, 0o644); err != nil {
		return err
	}

	settings, err := readSettings()
	if err != nil {
		return err
	}
	removeSkillOverride(settings)
	return writeSettings(settings)
}

// DisableSkill turns prism-concise off via skillOverrides without deleting
// its SKILL.md -- re-enabling is then instant, same as the hook toggle.
func DisableSkill() error {
	settings, err := readSettings()
	if err != nil {
		return err
	}
	setSkillOverride(settings, "off")
	return writeSettings(settings)
}

func skillOverridesMap(settings map[string]any) map[string]any {
	overrides, ok := settings["skillOverrides"].(map[string]any)
	if !ok {
		overrides = map[string]any{}
		settings["skillOverrides"] = overrides
	}
	return overrides
}

func skillOverrideState(settings map[string]any) string {
	overrides, ok := settings["skillOverrides"].(map[string]any)
	if !ok {
		return ""
	}
	state, _ := overrides[skillName].(string)
	return state
}

func setSkillOverride(settings map[string]any, state string) {
	skillOverridesMap(settings)[skillName] = state
}

func removeSkillOverride(settings map[string]any) {
	overrides, ok := settings["skillOverrides"].(map[string]any)
	if !ok {
		return
	}
	delete(overrides, skillName)
	if len(overrides) == 0 {
		delete(settings, "skillOverrides")
	}
}
