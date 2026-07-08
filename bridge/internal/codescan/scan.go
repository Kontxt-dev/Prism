// Package codescan walks a project directory and collects indexable source files.
package codescan

import (
	"crypto/sha256"
	"encoding/hex"
	"io/fs"
	"mime"
	"os"
	"path/filepath"
	"strings"
)

const maxFileSize = 2 * 1024 * 1024

var ignoreDirs = map[string]struct{}{
	".git": {}, ".hg": {}, ".svn": {}, "__pycache__": {}, ".pytest_cache": {},
	".mypy_cache": {}, "node_modules": {}, ".venv": {}, "venv": {}, "env": {},
	"dist": {}, "build": {}, ".next": {}, ".nuxt": {}, ".output": {},
	"coverage": {}, ".nyc_output": {}, "htmlcov": {}, "target": {}, "bin": {},
	"obj": {}, ".idea": {}, ".vscode": {},
}

var extLang = map[string]string{
	".py": "python", ".pyi": "python",
	".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
	".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript",
	".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin",
	".swift": "swift", ".c": "c", ".h": "c",
	".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
	".cs": "csharp", ".rb": "ruby", ".php": "php",
	".sh": "shell", ".bash": "shell", ".zsh": "shell",
	".yaml": "yaml", ".yml": "yaml", ".json": "json", ".toml": "toml",
	".md": "markdown", ".mdx": "markdown", ".sql": "sql",
	".html": "html", ".htm": "html", ".css": "css", ".scss": "css", ".sass": "css",
	".tf": "terraform", ".tfvars": "terraform",
}

// File holds a scanned source file ready for upload.
type File struct {
	Path        string
	Language    string
	ContentHash string
	Content     []byte
}

// ScanDirectory walks root and returns indexable files with content.
func ScanDirectory(root string) ([]File, error) {
	root = filepath.Clean(root)
	info, err := os.Stat(root)
	if err != nil || !info.IsDir() {
		return nil, err
	}

	var results []File
	gi := loadGitignore(root)
	err = filepath.WalkDir(root, func(path string, d fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return nil
		}

		rel, err := filepath.Rel(root, path)
		if err != nil {
			return nil
		}
		rel = filepath.ToSlash(rel)

		if d.IsDir() {
			name := d.Name()
			if _, skip := ignoreDirs[name]; skip {
				return filepath.SkipDir
			}
			if rel != "." && gi != nil && gi.match(rel+"/") {
				return filepath.SkipDir
			}
			if strings.HasPrefix(name, ".") && name != ".github" {
				return filepath.SkipDir
			}
			return nil
		}

		if gi != nil && gi.match(rel) {
			return nil
		}

		fi, err := d.Info()
		if err != nil || fi.Size() > maxFileSize {
			return nil
		}

		ext := strings.ToLower(filepath.Ext(path))
		lang := extLang[ext]
		if lang == "" {
			mimeType := mime.TypeByExtension(ext)
			if mimeType != "" && !strings.HasPrefix(mimeType, "text/") {
				return nil
			}
		}

		content, err := os.ReadFile(path)
		if err != nil {
			return nil
		}

		hash := sha256.Sum256(content)
		results = append(results, File{
			Path:        rel,
			Language:    lang,
			ContentHash: hex.EncodeToString(hash[:]),
			Content:     content,
		})
		return nil
	})
	return results, err
}

// Chunk splits files into batches of at most n items.
func Chunk(files []File, n int) [][]File {
	if n <= 0 {
		n = 40
	}
	var batches [][]File
	for i := 0; i < len(files); i += n {
		end := i + n
		if end > len(files) {
			end = len(files)
		}
		batches = append(batches, files[i:end])
	}
	return batches
}

// EstimateBatchSize returns approximate byte size of file contents in a batch.
func EstimateBatchSize(batch []File) int64 {
	var total int64
	for _, f := range batch {
		total += int64(len(f.Content))
	}
	return total
}

// SplitBySize splits files into batches capped by maxBytes (approximate).
func SplitBySize(files []File, maxBytes int64) [][]File {
	if maxBytes <= 0 {
		maxBytes = 3 * 1024 * 1024
	}
	var batches [][]File
	var current []File
	var size int64

	flush := func() {
		if len(current) > 0 {
			batches = append(batches, current)
			current = nil
			size = 0
		}
	}

	for _, f := range files {
		fileSize := int64(len(f.Content))
		if fileSize > maxBytes {
			flush()
			batches = append(batches, []File{f})
			continue
		}
		if size+fileSize > maxBytes && len(current) > 0 {
			flush()
		}
		current = append(current, f)
		size += fileSize
	}
	flush()
	return batches
}
