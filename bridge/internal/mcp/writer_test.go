package mcp

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestGlobalConfigPath_usesDotCursorOnAllPlatforms(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)

	path, err := GlobalConfigPath()
	if err != nil {
		t.Fatalf("GlobalConfigPath: %v", err)
	}

	want := filepath.Join(home, ".cursor", "mcp.json")
	if path != want {
		t.Fatalf("GlobalConfigPath() = %q, want %q", path, want)
	}
}

func TestGlobalConfigPaths_includesWindowsGlobalStorage(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("windows-specific paths")
	}
	home := t.TempDir()
	appData := filepath.Join(home, "AppData", "Roaming")
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	t.Setenv("APPDATA", appData)

	paths, err := globalConfigPaths()
	if err != nil {
		t.Fatalf("globalConfigPaths: %v", err)
	}
	if len(paths) < 2 {
		t.Fatalf("expected multiple paths, got %v", paths)
	}

	joined := strings.Join(paths, "|")
	if !strings.Contains(joined, ".cursor") {
		t.Fatalf("missing ~/.cursor path in %v", paths)
	}
	if !strings.Contains(joined, "cursor.mcp") {
		t.Fatalf("missing cursor.mcp path in %v", paths)
	}
}

func TestReadMergedConfig_skipsInvalidJSON(t *testing.T) {
	dir := t.TempDir()
	bad := filepath.Join(dir, "bad.json")
	good := filepath.Join(dir, "good.json")

	if err := os.WriteFile(bad, []byte(`{not json`), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(good, []byte(`{"mcpServers":{"other":{"url":"http://localhost/1"}}}`), 0o644); err != nil {
		t.Fatal(err)
	}

	merged := readMergedConfig([]string{bad, good})
	if len(merged.MCPServers) != 1 {
		t.Fatalf("expected 1 server, got %d", len(merged.MCPServers))
	}
	if merged.MCPServers["other"].URL != "http://localhost/1" {
		t.Fatalf("unexpected merge: %+v", merged.MCPServers)
	}
}

func TestWriteGlobal_writesPrimaryPath(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)

	if err := WriteGlobal("https://example.test/mcp", "token-abc"); err != nil {
		t.Fatalf("WriteGlobal: %v", err)
	}

	path, err := GlobalConfigPath()
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	content := string(data)
	if !strings.Contains(content, `"prism"`) || !strings.Contains(content, `https://example.test/mcp`) {
		t.Fatalf("unexpected config: %s", content)
	}
}
