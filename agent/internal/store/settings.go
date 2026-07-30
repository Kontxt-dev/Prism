package store

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
)

type Settings struct {
	AutoAttach        bool   `json:"auto_attach"`
	ProjectID         string `json:"project_id,omitempty"`
	CursorEnabled     bool   `json:"cursor_enabled"`
	ClaudeCodeEnabled bool   `json:"claude_code_enabled"`
}

func settingsPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".prism")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, "settings.json"), nil
}

func DefaultSettings() Settings {
	return Settings{AutoAttach: true}
}

func LoadSettings() (Settings, error) {
	path, err := settingsPath()
	if err != nil {
		return DefaultSettings(), err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return DefaultSettings(), nil
		}
		return DefaultSettings(), err
	}
	// Strip UTF-8 BOM (Windows editors / PowerShell Set-Content often add it).
	data = bytes.TrimPrefix(data, []byte{0xEF, 0xBB, 0xBF})
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(data, &raw); err != nil {
		return DefaultSettings(), err
	}
	s := DefaultSettings()
	_ = json.Unmarshal(data, &s)
	if _, ok := raw["auto_attach"]; !ok {
		s.AutoAttach = true
	}
	return s, nil
}

func SaveSettings(s Settings) error {
	path, err := settingsPath()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(s, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

func PrismDir() (string, error) {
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
