package scanner

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
	"github.com/prism-app/prism-agent/internal/hashutil"
)

var defaultIgnoreDirs = map[string]struct{}{
	".git": {}, ".hg": {}, ".svn": {}, "node_modules": {}, "__pycache__": {},
	".venv": {}, "venv": {}, "dist": {}, "build": {}, ".next": {}, "target": {},
	".idea": {}, ".cursor": {}, "coverage": {}, ".pytest_cache": {},
}

var languageExtensions = map[string]string{
	".py": "python", ".js": "javascript", ".jsx": "javascript",
	".ts": "typescript", ".tsx": "typescript", ".go": "go",
	".rs": "rust", ".java": "java", ".rb": "ruby", ".php": "php",
	".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".hpp": "cpp",
	".cs": "csharp", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
}

type FileRecord struct {
	Path        string
	ContentHash string
	Language    string
}

type ScanResult struct {
	Files []FileRecord
	Skip  int
}

func Scan(root string) (ScanResult, error) {
	root = filepath.Clean(root)
	specs, _ := loadGitignore(root)
	result := ScanResult{}

	err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		if rel == "." {
			return nil
		}
		rel = filepath.ToSlash(rel)

		if entry.IsDir() {
			name := entry.Name()
			if _, skip := defaultIgnoreDirs[name]; skip {
				return filepath.SkipDir
			}
			if ignored(rel+"/", specs) {
				return filepath.SkipDir
			}
			return nil
		}

		if ignored(rel, specs) {
			result.Skip++
			return nil
		}

		info, err := entry.Info()
		if err != nil {
			return err
		}
		if info.Size() > 2*1024*1024 {
			result.Skip++
			return nil
		}

		hash, err := hashutil.SHA256File(path)
		if err != nil {
			result.Skip++
			return nil
		}

		ext := strings.ToLower(filepath.Ext(rel))
		lang := languageExtensions[ext]
		result.Files = append(result.Files, FileRecord{
			Path:        rel,
			ContentHash: hash,
			Language:    lang,
		})
		return nil
	})
	return result, err
}

func loadGitignore(root string) ([]string, error) {
	path := filepath.Join(root, ".gitignore")
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, nil
	}
	lines := strings.Split(string(data), "\n")
	var patterns []string
	for _, line := range lines {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		patterns = append(patterns, line)
	}
	return patterns, nil
}

func ignored(path string, patterns []string) bool {
	for _, pattern := range patterns {
		if matched, _ := doublestar.Match(pattern, path); matched {
			return true
		}
	}
	return false
}
