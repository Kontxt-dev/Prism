package repos

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestReadRepoMetadata(t *testing.T) {
	root := t.TempDir()
	gitDir := filepath.Join(root, ".git")
	if err := os.MkdirAll(gitDir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(gitDir, "HEAD"), []byte("ref: refs/heads/main\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	config := `[core]
	repositoryformatversion = 0
[remote "origin"]
	url = https://github.com/example/demo.git
	fetch = +refs/heads/*:refs/remotes/origin/*
`
	if err := os.WriteFile(filepath.Join(gitDir, "config"), []byte(config), 0o644); err != nil {
		t.Fatal(err)
	}

	remote, branch := readRepoMetadata(root)
	if branch != "main" {
		t.Fatalf("expected branch main, got %q", branch)
	}
	if remote != "https://github.com/example/demo.git" {
		t.Fatalf("unexpected remote %q", remote)
	}
}

func TestDiscoverFreshFindsRepo(t *testing.T) {
	InvalidateCache()
	root := t.TempDir()
	repo := filepath.Join(root, "sample-app")
	gitDir := filepath.Join(repo, ".git")
	if err := os.MkdirAll(gitDir, 0o755); err != nil {
		t.Fatal(err)
	}

	found := scanRepos([]scanRoot{{path: root, maxDepth: 5}})
	if len(found) != 1 {
		t.Fatalf("expected 1 repo, got %d", len(found))
	}
	if found[0].Path != repo {
		t.Fatalf("expected path %q, got %q", repo, found[0].Path)
	}
}

func TestDiscoverUsesCache(t *testing.T) {
	InvalidateCache()
	cacheMu.Lock()
	cachedRepos = []Repo{{Path: "/cached/repo", Name: "repo"}}
	cachedAt = time.Now()
	cacheMu.Unlock()
	t.Cleanup(InvalidateCache)

	found := Discover()
	if len(found) != 1 || found[0].Path != "/cached/repo" {
		t.Fatalf("expected cached repo, got %+v", found)
	}
}

func TestShouldSkipDir(t *testing.T) {
	if !shouldSkipDir("AppData") {
		t.Fatal("expected AppData to be skipped")
	}
	if shouldSkipDir(".git") {
		t.Fatal("expected .git not to be skipped by shouldSkipDir")
	}
}
