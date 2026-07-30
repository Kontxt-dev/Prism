package cursorcache

import (
	"encoding/json"
	"os"
	"path/filepath"
	"time"

	"github.com/prism-app/prism-agent/internal/store"
)

// PromptCache is written by Cursor beforeSubmitPrompt and updated after Prism MCP fetch.
type PromptCache struct {
	Prompt         string    `json:"prompt"`
	ConversationID string    `json:"conversation_id,omitempty"`
	GenerationID   string    `json:"generation_id,omitempty"`
	PrismCalled    bool      `json:"prism_called"`
	UpdatedAt      time.Time `json:"updated_at"`
}

func cacheDir() (string, error) {
	root, err := store.PrismDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(root, "cursor-cache")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return dir, nil
}

// Path returns ~/.prism/cursor-cache/prompt.json.
func Path() (string, error) {
	dir, err := cacheDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "prompt.json"), nil
}

// Write persists the prompt cache (fail-open for callers).
func Write(c PromptCache) error {
	if c.UpdatedAt.IsZero() {
		c.UpdatedAt = time.Now().UTC()
	}
	path, err := Path()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

// Read loads the prompt cache. Returns (nil, nil) if missing.
func Read() (*PromptCache, error) {
	path, err := Path()
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return nil, nil
		}
		return nil, err
	}
	var c PromptCache
	if err := json.Unmarshal(data, &c); err != nil {
		return nil, err
	}
	return &c, nil
}

// MarkPrismCalled sets prism_called=true on the existing cache (no-op if missing).
func MarkPrismCalled() {
	c, err := Read()
	if err != nil || c == nil {
		return
	}
	c.PrismCalled = true
	c.UpdatedAt = time.Now().UTC()
	_ = Write(*c)
}
