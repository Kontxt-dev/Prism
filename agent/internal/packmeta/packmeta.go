package packmeta

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"time"

	"github.com/prism-app/prism-agent/internal/store"
)

const (
	// StrongMinConfidence: raise gate bar so mediocre packs do not block explore.
	StrongMinConfidence = 0.65
	// StrongTTL is how long a strong pack may gate explore tools.
	StrongTTL = 10 * time.Minute
	maxPaths  = 12
)

// Meta is persisted after each successful context fetch for hooks/gates.
type Meta struct {
	Provider    string    `json:"provider"`
	Query       string    `json:"query"`
	PackHash    string    `json:"pack_hash"`
	Confidence  float64   `json:"confidence"`
	Answerable  *bool     `json:"answerable,omitempty"`
	Strong      bool      `json:"strong"`
	Paths       []string  `json:"paths"`
	UpdatedAt   time.Time `json:"updated_at"`
	PrismCalled bool      `json:"prism_called,omitempty"`
}

func packsDir() (string, error) {
	root, err := store.PrismDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(root, "packs")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return dir, nil
}

// LastPath returns ~/.prism/packs/last.json.
func LastPath() (string, error) {
	dir, err := packsDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "last.json"), nil
}

// HashText returns a short sha256 of s (for fallback pack_hash).
func HashText(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])[:16]
}

// ComputeStrong implements the locked heuristic:
// confidence >= 0.65 AND answerable==true when answerability is present;
// else confidence >= 0.65 alone.
func ComputeStrong(confidence float64, answerable *bool) bool {
	if confidence < StrongMinConfidence {
		return false
	}
	if answerable == nil {
		return true
	}
	return *answerable
}

// CapPaths returns up to maxPaths non-empty unique paths preserving order.
func CapPaths(paths []string) []string {
	seen := map[string]struct{}{}
	out := make([]string, 0, maxPaths)
	for _, p := range paths {
		if p == "" {
			continue
		}
		if _, ok := seen[p]; ok {
			continue
		}
		seen[p] = struct{}{}
		out = append(out, p)
		if len(out) >= maxPaths {
			break
		}
	}
	return out
}

// Write persists meta to last.json. Failures are returned but callers should ignore them (fail-open).
func Write(m Meta) error {
	if m.UpdatedAt.IsZero() {
		m.UpdatedAt = time.Now().UTC()
	}
	m.Paths = CapPaths(m.Paths)
	m.Strong = ComputeStrong(m.Confidence, m.Answerable)
	path, err := LastPath()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(m, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

// Read loads last.json. Returns (nil, nil) if missing.
func Read() (*Meta, error) {
	path, err := LastPath()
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
	var m Meta
	if err := json.Unmarshal(data, &m); err != nil {
		return nil, err
	}
	return &m, nil
}

// IsStrong reports whether last pack is strong and fresh (within StrongTTL).
func IsStrong() bool {
	m, err := Read()
	if err != nil || m == nil {
		return false
	}
	if !m.Strong {
		return false
	}
	if time.Since(m.UpdatedAt) > StrongTTL {
		return false
	}
	return true
}

// SlimPointer builds a short anti-accumulation inject string from meta.
func SlimPointer(m *Meta) string {
	if m == nil {
		return "Prism pack active. Prefer previously cited paths. Call prism_context if evidence is insufficient."
	}
	paths := CapPaths(m.Paths)
	msg := "Prism pack unchanged (hash=" + m.PackHash + "). Prefer cited paths"
	if len(paths) > 0 {
		msg += ": " + joinPaths(paths)
	}
	msg += ". Call prism_context only if evidence is insufficient. Avoid Grep/Explore unless needed."
	return msg
}

func joinPaths(paths []string) string {
	if len(paths) == 0 {
		return ""
	}
	out := paths[0]
	for i := 1; i < len(paths); i++ {
		out += ", " + paths[i]
	}
	return out
}
