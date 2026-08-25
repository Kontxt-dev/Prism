package repos

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const discoveryCacheTTL = 3 * time.Minute

type Repo struct {
	Path      string `json:"path"`
	Name      string `json:"name"`
	RemoteURL string `json:"remote_url,omitempty"`
	Branch    string `json:"branch,omitempty"`
}

type scanRoot struct {
	path     string
	maxDepth int
}

var (
	cacheMu     sync.RWMutex
	cachedRepos []Repo
	cachedAt    time.Time
)

// Discover returns cached repo scan results when fresh; use DiscoverFresh to force rescan.
func Discover() []Repo {
	cacheMu.RLock()
	if cachedRepos != nil && time.Since(cachedAt) < discoveryCacheTTL {
		out := append([]Repo(nil), cachedRepos...)
		cacheMu.RUnlock()
		return out
	}
	cacheMu.RUnlock()
	return DiscoverFresh()
}

// DiscoverFresh scans local directories and refreshes the discovery cache.
func DiscoverFresh() []Repo {
	found := scanRepos(defaultScanRoots())
	cacheMu.Lock()
	cachedRepos = append([]Repo(nil), found...)
	cachedAt = time.Now()
	cacheMu.Unlock()
	return append([]Repo(nil), found...)
}

// InvalidateCache clears cached discovery results (e.g. on disconnect).
func InvalidateCache() {
	cacheMu.Lock()
	cachedRepos = nil
	cachedAt = time.Time{}
	cacheMu.Unlock()
}

func scanRepos(roots []scanRoot) []Repo {
	seen := map[string]struct{}{}
	var found []Repo
	for _, root := range roots {
		if info, err := os.Stat(root.path); err != nil || !info.IsDir() {
			continue
		}
		_ = filepath.WalkDir(root.path, func(path string, entry os.DirEntry, walkErr error) error {
			if walkErr != nil {
				return nil
			}
			if !entry.IsDir() {
				return nil
			}
			if shouldSkipDir(entry.Name()) {
				return filepath.SkipDir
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
			rel, err := filepath.Rel(root.path, path)
			if err != nil {
				return nil
			}
			if strings.Count(rel, string(os.PathSeparator)) > root.maxDepth {
				return filepath.SkipDir
			}
			return nil
		})
	}
	return found
}

func defaultScanRoots() []scanRoot {
	home, err := os.UserHomeDir()
	if err != nil {
		return nil
	}

	roots := []scanRoot{
		{path: filepath.Join(home, "Projects"), maxDepth: 5},
		{path: filepath.Join(home, "projects"), maxDepth: 5},
		{path: filepath.Join(home, "code"), maxDepth: 5},
		{path: filepath.Join(home, "dev"), maxDepth: 5},
		{path: filepath.Join(home, "src"), maxDepth: 5},
		{path: filepath.Join(home, "source"), maxDepth: 5},
		{path: filepath.Join(home, "repos"), maxDepth: 5},
		{path: filepath.Join(home, "workspace"), maxDepth: 5},
		{path: filepath.Join(home, "workspaces"), maxDepth: 5},
		{path: filepath.Join(home, "Documents", "GitHub"), maxDepth: 5},
		{path: filepath.Join(home, "Documents"), maxDepth: 4},
		{path: filepath.Join(home, "OneDrive"), maxDepth: 3},
		// Shallow scan of home for repos like ~/Prism without walking AppData, etc.
		{path: home, maxDepth: 3},
	}
	if wd, err := os.Getwd(); err == nil {
		roots = append([]scanRoot{{path: wd, maxDepth: 5}}, roots...)
	}
	return roots
}

func shouldSkipDir(name string) bool {
	switch name {
	case "node_modules", "vendor", ".venv", "venv", "AppData", "Application Data",
		"Local Settings", "Cookies", "Recent", "PrintHood", "NetHood",
		"SendTo", "Templates", "Start Menu", "Cache", "Caches", ".cache",
		"Library", "System Volume Information", "$Recycle.Bin":
		return true
	default:
		return strings.HasPrefix(name, ".") && name != ".git"
	}
}

// Describe validates a user-picked folder and builds a Repo from it, for
// manual "add a repo" flows outside the auto-discovery scan roots. Git
// metadata is optional — a folder without .git is still indexable.
func Describe(path string) (Repo, error) {
	clean := filepath.Clean(strings.TrimSpace(path))
	if clean == "" || clean == "." {
		return Repo{}, errors.New("enter a folder path")
	}
	info, err := os.Stat(clean)
	if err != nil {
		return Repo{}, errors.New("folder not found")
	}
	if !info.IsDir() {
		return Repo{}, errors.New("path is not a folder")
	}
	return describeRepo(clean), nil
}

func describeRepo(root string) Repo {
	name := filepath.Base(root)
	repo := Repo{Path: root, Name: name}
	repo.RemoteURL, repo.Branch = readRepoMetadata(root)
	return repo
}
