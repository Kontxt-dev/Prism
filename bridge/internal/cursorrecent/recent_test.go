package cursorrecent

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestFileURIToPath(t *testing.T) {
	project := filepath.Join(string(filepath.Separator), "Users", "alice", "project")
	got := fileURIToPath("file://" + project)
	if got != project {
		t.Fatalf("fileURIToPath unix = %q, want %q", got, project)
	}
}

func TestListFromWorkspaceStorage(t *testing.T) {
	root := t.TempDir()
	userData := filepath.Join(root, "Cursor")
	wsRoot := filepath.Join(userData, "User", "workspaceStorage", "abc123")
	project := filepath.Join(root, "my-project")
	if err := os.MkdirAll(project, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(wsRoot, 0o755); err != nil {
		t.Fatal(err)
	}
	wsJSON := filepath.Join(wsRoot, "workspace.json")
	folderURI := "file://" + filepath.ToSlash(project)
	if err := os.WriteFile(wsJSON, []byte(`{"folder":"`+folderURI+`"}`), 0o644); err != nil {
		t.Fatal(err)
	}
	_ = os.Chtimes(wsJSON, time.Now(), time.Now())

	entries, err := listInUserData(userData, "")
	if err != nil {
		t.Fatal(err)
	}
	if len(entries) != 1 || entries[0].Path != project {
		t.Fatalf("entries = %#v, want one entry for %q", entries, project)
	}
}

func TestListFilter(t *testing.T) {
	root := t.TempDir()
	userData := filepath.Join(root, "Cursor")
	wsRoot := filepath.Join(userData, "User", "workspaceStorage", "abc123")
	project := filepath.Join(root, "alpha-app")
	if err := os.MkdirAll(project, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(wsRoot, 0o755); err != nil {
		t.Fatal(err)
	}
	folderURI := "file://" + filepath.ToSlash(project)
	wsJSON := filepath.Join(wsRoot, "workspace.json")
	if err := os.WriteFile(wsJSON, []byte(`{"folder":"`+folderURI+`"}`), 0o644); err != nil {
		t.Fatal(err)
	}

	entries, err := listInUserData(userData, "alpha")
	if err != nil {
		t.Fatal(err)
	}
	if len(entries) != 1 {
		t.Fatalf("filter alpha: got %d entries", len(entries))
	}
	entries, err = listInUserData(userData, "missing")
	if err != nil {
		t.Fatal(err)
	}
	if len(entries) != 0 {
		t.Fatalf("filter missing: got %d entries", len(entries))
	}
}
