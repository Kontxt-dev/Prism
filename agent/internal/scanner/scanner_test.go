package scanner

import (
	"os"
	"path/filepath"
	"testing"
)

func TestIsAllowedPath_Traversal(t *testing.T) {
	root := t.TempDir()
	if _, err := IsAllowedPath(root, "../etc/passwd"); err == nil {
		t.Fatal("expected traversal to be rejected")
	}
	if _, err := IsAllowedPath(root, "a/../../b"); err == nil {
		t.Fatal("expected traversal to be rejected")
	}
}

func TestIsAllowedPath_Absolute(t *testing.T) {
	root := t.TempDir()
	if _, err := IsAllowedPath(root, "/etc/passwd"); err == nil {
		t.Fatal("expected absolute path to be rejected")
	}
	if _, err := IsAllowedPath(root, `C:\Windows\System32\config`); err == nil {
		t.Fatal("expected absolute path to be rejected")
	}
}

func TestIsAllowedPath_SecretDenied(t *testing.T) {
	root := t.TempDir()
	writeFile(t, filepath.Join(root, ".env"), "SECRET=1")
	writeFile(t, filepath.Join(root, "id_rsa"), "key")
	if _, err := IsAllowedPath(root, ".env"); err == nil {
		t.Fatal("expected .env to be denied")
	}
	if _, err := IsAllowedPath(root, "id_rsa"); err == nil {
		t.Fatal("expected id_rsa to be denied")
	}
}

func TestIsAllowedPath_IgnoredDir(t *testing.T) {
	root := t.TempDir()
	writeFile(t, filepath.Join(root, "node_modules", "pkg", "index.js"), "module.exports = {}")
	if _, err := IsAllowedPath(root, "node_modules/pkg/index.js"); err == nil {
		t.Fatal("expected a file under a default-ignored directory to be denied")
	}
}

func TestIsAllowedPath_Allowed(t *testing.T) {
	root := t.TempDir()
	writeFile(t, filepath.Join(root, "src", "main.go"), "package main")
	abs, err := IsAllowedPath(root, "src/main.go")
	if err != nil {
		t.Fatalf("expected src/main.go to be allowed, got error: %v", err)
	}
	want := filepath.Clean(filepath.Join(root, "src", "main.go"))
	if abs != want {
		t.Fatalf("expected resolved path %q, got %q", want, abs)
	}
}

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}
