package parsecache

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"

	"github.com/prism-app/prism-agent/internal/parser"
)

type Dir struct {
	root string
}

func Open(home string) *Dir {
	return &Dir{root: filepath.Join(home, ".prism", "parse-cache")}
}

func (d *Dir) hash(content []byte) string {
	sum := sha256.Sum256(content)
	return hex.EncodeToString(sum[:])
}

func (d *Dir) path(contentHash string) string {
	return filepath.Join(d.root, contentHash+".json")
}

func (d *Dir) Load(content []byte) (*parser.Result, bool) {
	if d == nil {
		return nil, false
	}
	entry := d.path(d.hash(content))
	data, err := os.ReadFile(entry)
	if err != nil {
		return nil, false
	}
	var result parser.Result
	if err := json.Unmarshal(data, &result); err != nil {
		return nil, false
	}
	return &result, true
}

func (d *Dir) Save(content []byte, result *parser.Result) error {
	if d == nil {
		return nil
	}
	if err := os.MkdirAll(d.root, 0o755); err != nil {
		return err
	}
	data, err := json.Marshal(result)
	if err != nil {
		return err
	}
	return os.WriteFile(d.path(d.hash(content)), data, 0o644)
}
