// Package pending stores Bridge events when the user is not yet paired.
// Events are flushed to the API once a device token is available.
package pending

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"sync"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
)

const pendingFileName = "pending_events.jsonl"

// Item is one queued event before pairing.
type Item struct {
	EventType   string                 `json:"event_type"`
	ProjectRoot string                 `json:"project_root"`
	Payload     map[string]interface{} `json:"payload"`
	AddedAt     time.Time              `json:"added_at"`
}

var mu sync.Mutex

// Enqueue appends an event to the pending queue.
func Enqueue(eventType, projectRoot string, payload map[string]interface{}) error {
	mu.Lock()
	defer mu.Unlock()

	fp, err := path()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(fp), 0o700); err != nil {
		return err
	}
	f, err := os.OpenFile(fp, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()

	item := Item{
		EventType:   eventType,
		ProjectRoot: projectRoot,
		Payload:     payload,
		AddedAt:     time.Now().UTC(),
	}
	line, err := json.Marshal(item)
	if err != nil {
		return err
	}
	_, err = f.WriteString(string(line) + "\n")
	return err
}

// Flush sends all pending events via client and clears the queue on success.
func Flush(client *api.Client, deviceToken string) int {
	if client == nil || deviceToken == "" {
		return 0
	}

	mu.Lock()
	items, err := readAll()
	if err != nil || len(items) == 0 {
		mu.Unlock()
		return 0
	}
	mu.Unlock()

	sent := 0
	var remaining []Item
	for _, item := range items {
		if item.EventType == "workspace_opened" {
			source, _ := item.Payload["source"].(string)
			if source != "" && !isAllowedSyncSource(source) {
				continue
			}
		}
		event := api.BridgeEvent{
			EventType:   item.EventType,
			DeviceToken: deviceToken,
			ProjectRoot: item.ProjectRoot,
			Payload:     item.Payload,
		}
		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		_, sendErr := client.SendEvent(ctx, event)
		cancel()
		if sendErr != nil {
			remaining = append(remaining, item)
			continue
		}
		sent++
	}

	mu.Lock()
	if len(remaining) == 0 {
		_ = os.Remove(mustPath())
	} else {
		_ = writeAll(remaining)
	}
	mu.Unlock()
	return sent
}

func readAll() ([]Item, error) {
	fp, err := path()
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(fp)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var items []Item
	for _, line := range splitLines(string(data)) {
		if line == "" {
			continue
		}
		var item Item
		if err := json.Unmarshal([]byte(line), &item); err == nil {
			items = append(items, item)
		}
	}
	return items, nil
}

func writeAll(items []Item) error {
	fp, err := path()
	if err != nil {
		return err
	}
	tmp := fp + ".tmp"
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	for _, item := range items {
		line, _ := json.Marshal(item)
		_, _ = f.WriteString(string(line) + "\n")
	}
	f.Close()
	return os.Rename(tmp, fp)
}

func path() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".config", "prism", pendingFileName), nil
}

func mustPath() string {
	p, _ := path()
	return p
}

func splitLines(s string) []string {
	var lines []string
	start := 0
	for i, c := range s {
		if c == '\n' {
			lines = append(lines, s[start:i])
			start = i + 1
		}
	}
	if start < len(s) {
		lines = append(lines, s[start:])
	}
	return lines
}

// Count returns pending event count (for health diagnostics).
func Count() int {
	mu.Lock()
	defer mu.Unlock()
	items, err := readAll()
	if err != nil {
		return 0
	}
	return len(items)
}

// Drain reads all pending items without deleting (used in tests).
func Drain() ([]Item, error) {
	mu.Lock()
	defer mu.Unlock()
	return readAll()
}

// Clear removes all pending events.
func Clear() error {
	mu.Lock()
	defer mu.Unlock()
	return os.Remove(mustPath())
}

func isAllowedSyncSource(source string) bool {
	switch source {
	case "sync-workspace", "ui_sync", "web_sync", "mcp_sync", "bridge_sync":
		return true
	default:
		return false
	}
}
