package scanner

import (
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
	"github.com/prism-app/prism-agent/internal/hashutil"
)

const maxFiles = 50000
const maxFileBytes = 2 * 1024 * 1024

var defaultIgnoreDirs = map[string]struct{}{
	".git": {}, ".hg": {}, ".svn": {}, "node_modules": {}, "__pycache__": {},
	".venv": {}, "venv": {}, "dist": {}, "build": {}, ".next": {}, "_next": {}, "target": {},
	".idea": {}, ".cursor": {}, "coverage": {}, ".pytest_cache": {},
	".mypy_cache": {}, ".ruff_cache": {},
}

// Canonical language map shared with backend scanner.py.
var languageExtensions = map[string]string{
	".py": "python", ".js": "javascript", ".jsx": "javascript",
	".mjs": "javascript", ".cjs": "javascript",
	".ts": "typescript", ".tsx": "typescript", ".go": "go",
	".mts": "typescript", ".cts": "typescript",
	".rs": "rust", ".java": "java", ".rb": "ruby", ".php": "php",
	".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".hpp": "cpp",
	".cs": "csharp", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
	".md": "markdown", ".rst": "restructuredtext", ".txt": "text",
	".yaml": "yaml", ".yml": "yaml", ".json": "json", ".toml": "toml",
	".xml": "xml", ".sql": "sql", ".sh": "shell", ".bash": "shell", ".zsh": "shell",
	".tf": "terraform", ".proto": "protobuf", ".graphql": "graphql", ".gql": "graphql",
	".ini": "ini", ".cfg": "ini", ".properties": "ini", ".gradle": "gradle",
	".html": "html", ".htm": "html",
	".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
	".vue": "vue", ".svelte": "svelte", ".astro": "astro",
	".env": "dotenv",
}

var documentBasenames = map[string]string{
	"dockerfile": "dockerfile", "makefile": "makefile", "cmakelists.txt": "cmake",
	"docker-compose.yml": "yaml", "docker-compose.yaml": "yaml",
	"compose.yml": "yaml", "compose.yaml": "yaml",
	".env": "dotenv", ".env.local": "dotenv", ".env.example": "dotenv",
	"pyproject.toml": "toml", "cargo.toml": "toml",
	"package.json": "json", "tsconfig.json": "json",
	"go.mod": "gomod", "go.sum": "gomod", "go.work": "gomod", "go.work.sum": "gomod",
	"pipfile": "toml",
	"gemfile": "text", "rakefile": "text", "procfile": "text",
}

func detectLanguage(rel string) string {
	base := strings.ToLower(filepath.Base(rel))
	if lang, ok := documentBasenames[base]; ok {
		return lang
	}
	if strings.HasPrefix(base, ".env.") {
		return "dotenv"
	}
	if strings.HasPrefix(base, "dockerfile") {
		return "dockerfile"
	}
	ext := strings.ToLower(filepath.Ext(rel))
	return languageExtensions[ext]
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

type ignoreSpec struct {
	prefix   string
	patterns []string
}

func Scan(root string) (ScanResult, error) {
	root = filepath.Clean(root)
	specs, _ := loadIgnoreSpecs(root)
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
			if ignored(rel+"/", specs) || ignored(rel, specs) {
				return filepath.SkipDir
			}
			return nil
		}

		base := entry.Name()
		if base == ".gitignore" || base == ".cursorignore" || base == ".prismignore" {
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
		if info.Size() > maxFileBytes {
			result.Skip++
			return nil
		}

		if secretDenied(rel) {
			result.Skip++
			return nil
		}

		lang := detectLanguage(rel)
		if lang == "" {
			result.Skip++
			return nil
		}

		if len(result.Files) >= maxFiles {
			result.Skip++
			return nil
		}

		hash, err := hashutil.SHA256NormalizedFile(path)
		if err != nil {
			result.Skip++
			return nil
		}

		result.Files = append(result.Files, FileRecord{
			Path:        rel,
			ContentHash: hash,
			Language:    lang,
		})
		return nil
	})
	return result, err
}

func loadIgnoreSpecs(root string) ([]ignoreSpec, error) {
	var specs []ignoreSpec
	_ = filepath.WalkDir(root, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil || entry == nil {
			return walkErr
		}
		if entry.IsDir() {
			name := entry.Name()
			if _, skip := defaultIgnoreDirs[name]; skip && path != root {
				return filepath.SkipDir
			}
			return nil
		}
		base := entry.Name()
		if base != ".gitignore" && base != ".cursorignore" && base != ".prismignore" {
			return nil
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return nil
		}
		relDir, err := filepath.Rel(root, filepath.Dir(path))
		if err != nil {
			return nil
		}
		prefix := ""
		if relDir != "." {
			prefix = filepath.ToSlash(relDir)
		}
		patterns := parseIgnorePatterns(string(data))
		if len(patterns) > 0 {
			specs = append(specs, ignoreSpec{prefix: prefix, patterns: patterns})
		}
		return nil
	})
	return specs, nil
}

func parseIgnorePatterns(data string) []string {
	lines := strings.Split(data, "\n")
	var patterns []string
	for _, line := range lines {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		patterns = append(patterns, line)
	}
	return patterns
}

func ignored(path string, specs []ignoreSpec) bool {
	for _, spec := range specs {
		local := path
		if spec.prefix != "" {
			if path == spec.prefix || strings.HasPrefix(path, spec.prefix+"/") {
				local = strings.TrimPrefix(path[len(spec.prefix):], "/")
			} else {
				continue
			}
		}
		for _, pattern := range spec.patterns {
			if matched, _ := doublestar.Match(pattern, local); matched {
				return true
			}
			if matched, _ := doublestar.Match(pattern, path); matched {
				return true
			}
		}
	}
	return false
}

func secretDenied(rel string) bool {
	base := strings.ToLower(filepath.Base(rel))
	if base == ".env.example" || base == ".env.sample" || base == ".env.template" || base == ".env.dist" {
		return false
	}
	if base == ".env" || strings.HasPrefix(base, ".env.") {
		return true
	}
	switch {
	case strings.HasSuffix(base, ".pem"), strings.HasSuffix(base, ".p12"), strings.HasSuffix(base, ".pfx"),
		strings.HasSuffix(base, ".key"), strings.HasSuffix(base, ".keystore"), strings.HasSuffix(base, ".jks"):
		return true
	}
	if base == "id_rsa" || base == "id_dsa" || base == "id_ecdsa" || base == "id_ed25519" {
		return true
	}
	if base == "credentials.json" || base == "service-account.json" || base == ".npmrc" || base == ".pypirc" {
		return true
	}
	if strings.Contains(strings.ToLower(rel), "/secrets/") || strings.Contains(strings.ToLower(rel), "\\secrets\\") {
		return true
	}
	return false
}

// IsAllowedPath is the authoritative boundary for a live (non-indexing) file
// read requested by the backend over the agent WebSocket RPC channel: it
// resolves relPath against root and rejects anything that would escape root,
// or that indexing itself would already exclude (default-ignored
// directories, .gitignore/.prismignore patterns, or a secret-denied
// filename). Returns the resolved absolute path on success.
func IsAllowedPath(root, relPath string) (string, error) {
	relPath = filepath.ToSlash(strings.TrimSpace(relPath))
	isWindowsDriveLetter := len(relPath) >= 2 && relPath[1] == ':'
	if relPath == "" ||
		strings.Contains(relPath, "..") ||
		filepath.IsAbs(relPath) ||
		strings.HasPrefix(relPath, "/") ||
		isWindowsDriveLetter {
		// Rejected independent of host OS: filepath.IsAbs alone only
		// recognizes the current platform's absolute-path syntax (e.g. a
		// bare "/etc/passwd" is not "absolute" by Go's definition on
		// Windows), but a request carrying either syntax is never a
		// legitimate project-relative path.
		return "", fmt.Errorf("invalid path: %q", relPath)
	}

	root = filepath.Clean(root)
	abs := filepath.Clean(filepath.Join(root, filepath.FromSlash(relPath)))
	rel, err := filepath.Rel(root, abs)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("path escapes project root: %q", relPath)
	}
	relSlash := filepath.ToSlash(rel)

	for _, part := range strings.Split(relSlash, "/") {
		if _, skip := defaultIgnoreDirs[part]; skip {
			return "", fmt.Errorf("path is in an ignored directory: %q", relPath)
		}
	}
	if secretDenied(relSlash) {
		return "", fmt.Errorf("path is denied: %q", relPath)
	}
	specs, _ := loadIgnoreSpecs(root)
	if ignored(relSlash, specs) {
		return "", fmt.Errorf("path is ignored: %q", relPath)
	}
	return abs, nil
}
