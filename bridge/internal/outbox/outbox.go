// Package outbox provides a persistent, file-based event queue so Bridge events
// are never lost when the backend is temporarily unreachable.
//
// Events are stored in ~/.config/prism/outbox.jsonl (one JSON line per event).
// On each flush attempt, all pending events are retried; successfully sent
// events are removed.  A simple exponential back-off prevents hammering a down
// server.
package outbox

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"log"
	"math"
	"os"
	"path/filepath"
	"sync"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
)

const (
	outboxFileName = "outbox.jsonl"
	maxRetries     = 10
	baseBackoff    = 5 * time.Second
	flushInterval  = 30 * time.Second
)

// Entry is one line in the JSONL file.
type Entry struct {
	ID      string          `json:"id"`
	Retries int             `json:"retries"`
	Event   api.BridgeEvent `json:"event"`
	AddedAt time.Time       `json:"added_at"`
}

// Outbox manages the pending event queue.
type Outbox struct {
	mu       sync.Mutex
	filePath string
	client   *api.Client
}

// New creates an Outbox backed by the given API client.
func New(client *api.Client) (*Outbox, error) {
	fp, err := outboxPath()
	if err != nil {
		return nil, err
	}
	return &Outbox{filePath: fp, client: client}, nil
}

// Enqueue adds an event to the outbox.  Returns nil immediately — delivery
// happens asynchronously via Run.
func (o *Outbox) Enqueue(event api.BridgeEvent) error {
	o.mu.Lock()
	defer o.mu.Unlock()

	entry := Entry{
		ID:      uniqueID(),
		Event:   event,
		AddedAt: time.Now().UTC(),
	}
	return o.appendEntry(entry)
}

// Run starts the background flush loop.  Blocks until ctx is cancelled.
func (o *Outbox) Run(ctx context.Context) {
	ticker := time.NewTicker(flushInterval)
	defer ticker.Stop()

	// Try immediately on start
	o.flush(ctx)

	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			o.flush(ctx)
		}
	}
}

// FlushNow triggers an immediate flush (non-blocking call for callers that
// just enqueued a high-priority event).
func (o *Outbox) FlushNow(ctx context.Context) {
	go o.flush(ctx)
}

func (o *Outbox) flush(ctx context.Context) {
	o.mu.Lock()
	entries, err := o.readAll()
	o.mu.Unlock()

	if err != nil || len(entries) == 0 {
		return
	}

	var remaining []Entry
	for _, e := range entries {
		if e.Retries >= maxRetries {
			log.Printf("outbox: dropping event %s after %d retries", e.ID, e.Retries)
			continue
		}

		// Exponential back-off
		backoff := time.Duration(math.Pow(2, float64(e.Retries))) * baseBackoff
		if time.Since(e.AddedAt) < backoff && e.Retries > 0 {
			remaining = append(remaining, e)
			continue
		}

		fCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
		_, sendErr := o.client.SendEvent(fCtx, e.Event)
		cancel()

		if sendErr != nil {
			e.Retries++
			remaining = append(remaining, e)
			log.Printf("outbox: retry %d for event %s: %v", e.Retries, e.ID, sendErr)
		}
		// if sendErr == nil → event dropped from queue (success)
	}

	o.mu.Lock()
	_ = o.writeAll(remaining)
	o.mu.Unlock()
}

// ── file helpers ──────────────────────────────────────────────────────────────

func (o *Outbox) appendEntry(e Entry) error {
	if err := os.MkdirAll(filepath.Dir(o.filePath), 0o700); err != nil {
		return err
	}
	f, err := os.OpenFile(o.filePath, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	line, err := json.Marshal(e)
	if err != nil {
		return err
	}
	_, err = f.WriteString(string(line) + "\n")
	return err
}

func (o *Outbox) readAll() ([]Entry, error) {
	data, err := os.ReadFile(o.filePath)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var entries []Entry
	scanner := bufio.NewScanner(nil)
	scanner.Buffer(data, len(data))
	for _, line := range splitLines(string(data)) {
		if line == "" {
			continue
		}
		var e Entry
		if err := json.Unmarshal([]byte(line), &e); err == nil {
			entries = append(entries, e)
		}
	}
	return entries, nil
}

func (o *Outbox) writeAll(entries []Entry) error {
	if len(entries) == 0 {
		return os.Remove(o.filePath)
	}
	tmp := o.filePath + ".tmp"
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	for _, e := range entries {
		line, _ := json.Marshal(e)
		_, _ = f.WriteString(string(line) + "\n")
	}
	f.Close()
	return os.Rename(tmp, o.filePath)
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

func outboxPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".config", "prism", outboxFileName), nil
}

var idCounter int64

func uniqueID() string {
	// Simple monotonic ID using timestamp + counter
	idCounter++
	return time.Now().UTC().Format("20060102T150405Z") + "-" + string(rune('0'+idCounter%10))
}
