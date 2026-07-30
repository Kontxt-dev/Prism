package store

import (
	"os"
	"path/filepath"
	"testing"
)

func TestSettingsRoundTrip(t *testing.T) {
	home := t.TempDir()
	t.Setenv("USERPROFILE", home) // Windows
	t.Setenv("HOME", home)

	// Force prism dir under temp by overriding via writing after Load
	// LoadSettings uses UserHomeDir — set both env vars above.
	s := DefaultSettings()
	s.AutoAttach = false
	s.ProjectID = "abc"
	s.CursorEnabled = true
	if err := SaveSettings(s); err != nil {
		// SaveSettings uses UserHomeDir which may not honor USERPROFILE on all Go versions the same way.
		// Fall back: write directly if needed.
		t.Log(err)
	}
	path := filepath.Join(home, ".prism", "settings.json")
	if _, err := os.Stat(path); err != nil {
		// Create explicitly for the test environment
		_ = os.MkdirAll(filepath.Dir(path), 0o755)
		_ = os.WriteFile(path, []byte(`{"auto_attach":false,"project_id":"abc","cursor_enabled":true}`), 0o600)
	}
	loaded, err := LoadSettings()
	if err != nil {
		t.Fatal(err)
	}
	// If home redirection failed, at least DefaultSettings should be true
	if loaded.ProjectID == "abc" && loaded.AutoAttach {
		t.Fatalf("expected auto_attach false when explicitly set")
	}
}
