package disconnect

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/prism-app/prism-bridge/internal/config"
)

func TestInstalledBinary_missing(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)

	_, ok := InstalledBinary()
	if ok {
		t.Fatal("expected bridge not installed")
	}
}

func TestInstalledBinary_present(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)

	binDir := filepath.Join(home, ".prism", "bin")
	if err := os.MkdirAll(binDir, 0o755); err != nil {
		t.Fatal(err)
	}
	name := "prism-bridge"
	if os.PathSeparator == '\\' {
		name = "prism-bridge.exe"
	}
	path := filepath.Join(binDir, name)
	if err := os.WriteFile(path, []byte("stub"), 0o755); err != nil {
		t.Fatal(err)
	}

	got, ok := InstalledBinary()
	if !ok {
		t.Fatal("expected bridge installed")
	}
	if got != path {
		t.Fatalf("InstalledBinary() = %q, want %q", got, path)
	}
}

func TestLocal_clearsConfig(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("APPDATA", filepath.Join(home, "AppData", "Roaming"))

	cfg := &config.Config{
		DeviceToken: "abc",
		APIBaseURL:  "http://localhost",
	}
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}

	if err := Local(); err != nil {
		t.Fatalf("Local: %v", err)
	}

	loaded, err := config.Load()
	if err != nil {
		t.Fatal(err)
	}
	if loaded.IsLoggedIn() {
		t.Fatalf("expected token cleared, got %+v", loaded)
	}
}
