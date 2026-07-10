package repos

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

type Repo struct {
	Path      string `json:"path"`
	Name      string `json:"name"`
	RemoteURL string `json:"remote_url,omitempty"`
	Branch    string `json:"branch,omitempty"`
}

func Discover() []Repo {
	home, err := os.UserHomeDir()
	if err != nil {
		return nil
	}
	roots := []string{
		home,
		filepath.Join(home, "Projects"),
		filepath.Join(home, "projects"),
		filepath.Join(home, "code"),
		filepath.Join(home, "dev"),
		filepath.Join(home, "Documents"),
		filepath.Join(home, "src"),
	}
	if wd, err := os.Getwd(); err == nil {
		roots = append([]string{wd}, roots...)
	}

	seen := map[string]struct{}{}
	var found []Repo
	for _, root := range roots {
		if info, err := os.Stat(root); err != nil || !info.IsDir() {
			continue
		}
		_ = filepath.WalkDir(root, func(path string, entry os.DirEntry, walkErr error) error {
			if walkErr != nil {
				return nil
			}
			if !entry.IsDir() {
				return nil
			}
			if entry.Name() == ".git" {
				repoRoot := filepath.Dir(path)
				if _, ok := seen[repoRoot]; ok {
					return filepath.SkipDir
				}
				seen[repoRoot] = struct{}{}
				found = append(found, describeRepo(repoRoot))
				return filepath.SkipDir
			}
			if entry.Name() == "node_modules" || entry.Name() == "vendor" || entry.Name() == ".venv" {
				return filepath.SkipDir
			}
			// Limit depth from each root
			rel, _ := filepath.Rel(root, path)
			if strings.Count(rel, string(os.PathSeparator)) > 4 {
				return filepath.SkipDir
			}
			return nil
		})
	}
	return found
}

func describeRepo(root string) Repo {
	name := filepath.Base(root)
	repo := Repo{Path: root, Name: name}
	repo.RemoteURL = gitOutput(root, "remote", "get-url", "origin")
	repo.Branch = gitOutput(root, "rev-parse", "--abbrev-ref", "HEAD")
	return repo
}

func gitOutput(dir string, args ...string) string {
	cmd := exec.Command("git", args...)
	cmd.Dir = dir
	out, err := cmd.Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(out))
}
