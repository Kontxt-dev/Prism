package codescan

import (
	"crypto/sha256"
	"encoding/hex"
	"mime"
	"os"
	"path/filepath"
	"strings"
)

// ReadRelativeFile reads a single indexable file under root.
func ReadRelativeFile(root, relPath string) (File, error) {
	root = filepath.Clean(root)
	rel := filepath.ToSlash(strings.TrimPrefix(relPath, "/"))
	abs := filepath.Join(root, filepath.FromSlash(rel))

	info, err := os.Stat(abs)
	if err != nil {
		return File{}, err
	}
	if info.IsDir() || info.Size() > maxFileSize {
		return File{}, os.ErrInvalid
	}

	ext := strings.ToLower(filepath.Ext(abs))
	lang := extLang[ext]
	if lang == "" {
		mimeType := mime.TypeByExtension(ext)
		if mimeType != "" && !strings.HasPrefix(mimeType, "text/") {
			return File{}, os.ErrInvalid
		}
	}

	content, err := os.ReadFile(abs)
	if err != nil {
		return File{}, err
	}
	hash := sha256.Sum256(content)
	return File{
		Path:        rel,
		Language:    lang,
		ContentHash: hex.EncodeToString(hash[:]),
		Content:     content,
	}, nil
}
