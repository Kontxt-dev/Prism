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

// prism-build ships with the hook rather than behind its own toggle: it
// directs the model to the prism MCP tools, which only exist while the
// hook integration is enabled. Enable()/Disable() install and toggle it.
//
//go:embed assets/skills/prism-build/SKILL.md
var buildSkillFile []byte

const (
	skillName      = "prism-concise"
	buildSkillName = "prism-build"
)

func skillPath(name string) (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".claude", "skills", name)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, "SKILL.md"), nil
}

// SkillInstalled reports whether prism-concise's SKILL.md has been written
// to the personal skills directory.
func SkillInstalled() bool {
	path, err := skillPath(skillName)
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
	return skillOverrideState(settings, skillName) != "off"
}

// EnableSkill writes the embedded SKILL.md to the personal skills directory
// and clears any prior skillOverrides entry turning it off.
func EnableSkill() error {
	if err := writeSkill(skillName, skillFile); err != nil {
		return err
	}
	settings, err := readSettings()
	if err != nil {
		return err
	}
	removeSkillOverride(settings, skillName)
	return writeSettings(settings)
}

func writeSkill(name string, content []byte) error {
	path, err := skillPath(name)
	if err != nil {
		return err
	}
	return os.WriteFile(path, content, 0o644)
}

// DisableSkill turns prism-concise off via skillOverrides without deleting
// its SKILL.md -- re-enabling is then instant, same as the hook toggle.
func DisableSkill() error {
	settings, err := readSettings()
	if err != nil {
		return err
	}
	setSkillOverride(settings, skillName, "off")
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

func skillOverrideState(settings map[string]any, name string) string {
	overrides, ok := settings["skillOverrides"].(map[string]any)
	if !ok {
		return ""
	}
	state, _ := overrides[name].(string)
	return state
}

func setSkillOverride(settings map[string]any, name, state string) {
	skillOverridesMap(settings)[name] = state
}

func removeSkillOverride(settings map[string]any, name string) {
	overrides, ok := settings["skillOverrides"].(map[string]any)
	if !ok {
		return
	}
	delete(overrides, name)
	if len(overrides) == 0 {
		delete(settings, "skillOverrides")
	}
}

// skillFileExists checks for a skill's SKILL.md without creating its
// directory the way skillPath does.
func skillFileExists(name string) bool {
	home, err := os.UserHomeDir()
	if err != nil {
		return false
	}
	_, err = os.Stat(filepath.Join(home, ".claude", "skills", name, "SKILL.md"))
	return err == nil
}
