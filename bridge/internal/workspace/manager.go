// Package workspace tracks the currently active workspace (Cursor project root)
// and persists it to disk so the daemon survives restarts.
package workspace

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"sync"
	"time"
)

const stateFileName = "workspace_state.json"

// State is stored on disk.
type State struct {
	ActiveRoot string    `json:"active_root"`
	OpenedAt   time.Time `json:"opened_at"`
}

// Manager keeps the active workspace root in memory and persisted to disk.
type Manager struct {
	mu       sync.RWMutex
	state    State
	filePath string
}

// New creates a Manager; loads persisted state if it exists.
func New() (*Manager, error) {
	fp, err := statePath()
	if err != nil {
		return nil, err
	}
	m := &Manager{filePath: fp}
	_ = m.load() // ignore error — file may not exist yet
	return m, nil
}

// Active returns the current active workspace root (empty string if none).
func (m *Manager) Active() string {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.state.ActiveRoot
}

// SetActive updates the active workspace and persists.
func (m *Manager) SetActive(root string) error {
	m.mu.Lock()
	m.state = State{ActiveRoot: root, OpenedAt: time.Now().UTC()}
	m.mu.Unlock()
	return m.save()
}

// Clear resets the active workspace.
func (m *Manager) Clear() error {
	return m.SetActive("")
}

func (m *Manager) load() error {
	data, err := os.ReadFile(m.filePath)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	return json.Unmarshal(data, &m.state)
}

func (m *Manager) save() error {
	if err := os.MkdirAll(filepath.Dir(m.filePath), 0o700); err != nil {
		return err
	}
	data, err := json.MarshalIndent(m.state, "", "  ")
	if err != nil {
		return err
	}
	tmp := m.filePath + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, m.filePath)
}

func statePath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".config", "prism", stateFileName), nil
}
