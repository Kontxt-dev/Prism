// Package watcher monitors a workspace directory and sends file-change events
// to the Prism Bridge API.
package watcher

import (
	"context"
	"io/fs"
	"log"
	"path/filepath"
	"strings"
	"time"

	"github.com/fsnotify/fsnotify"
	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
)

// IgnoreDirs are skipped during watch setup.
var ignoreDirs = map[string]bool{
	".git": true, "node_modules": true, ".venv": true, "venv": true,
	"__pycache__": true, ".next": true, "dist": true, "build": true,
	".idea": true, ".vscode": true, "target": true,
}

// ignoredExt are skipped on write events (build artifacts, etc.).
var ignoredExt = map[string]bool{
	".pyc": true, ".pyo": true, ".class": true, ".o": true,
	".a": true, ".so": true, ".dll": true, ".exe": true,
	".cache": true, ".log": true, ".tmp": true,
}

// debounce window — collect changes for this long before sending
const debounceWindow = 2 * time.Second

// Watcher watches a workspace and sends file events.
type Watcher struct {
	client      *api.Client
	cfg         *config.Config
	projectRoot string
	fsw         *fsnotify.Watcher
	pending     map[string]time.Time
	done        chan struct{}
	onChanges   func(paths []string)
}

// SetOnChanges registers a callback invoked with relative paths after debounce.
func (w *Watcher) SetOnChanges(fn func(paths []string)) {
	w.onChanges = fn
}

// New creates a Watcher for the given workspace.
func New(cfg *config.Config, projectRoot string) (*Watcher, error) {
	fsw, err := fsnotify.NewWatcher()
	if err != nil {
		return nil, err
	}
	client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	return &Watcher{
		client:      client,
		cfg:         cfg,
		projectRoot: filepath.Clean(projectRoot),
		fsw:         fsw,
		pending:     make(map[string]time.Time),
		done:        make(chan struct{}),
	}, nil
}

// Start begins watching.  Call Stop to terminate.
func (w *Watcher) Start(ctx context.Context) error {
	if err := w.addRecursive(w.projectRoot); err != nil {
		return err
	}

	// Send workspace_opened immediately
	_ = w.sendEvent(ctx, "workspace_opened", "", nil)

	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return nil
		case <-w.done:
			return nil

		case event, ok := <-w.fsw.Events:
			if !ok {
				return nil
			}
			if w.shouldIgnore(event.Name) {
				continue
			}
			if event.Has(fsnotify.Write) || event.Has(fsnotify.Create) || event.Has(fsnotify.Remove) {
				w.pending[event.Name] = time.Now()
			}

		case err, ok := <-w.fsw.Errors:
			if !ok {
				return nil
			}
			log.Printf("fsnotify error: %v", err)

		case now := <-ticker.C:
			w.flushPending(ctx, now)
		}
	}
}

func (w *Watcher) Stop() {
	close(w.done)
	w.fsw.Close()
}

func (w *Watcher) flushPending(ctx context.Context, now time.Time) {
	var toSend []api.BridgeEvent
	var relPaths []string
	for path, ts := range w.pending {
		if now.Sub(ts) >= debounceWindow {
			relPath, err := filepath.Rel(w.projectRoot, path)
			if err != nil {
				relPath = path
			}
			relPaths = append(relPaths, relPath)
			toSend = append(toSend, api.BridgeEvent{
				EventType:   "file_changed",
				DeviceToken: w.cfg.DeviceToken,
				ProjectRoot: w.projectRoot,
				Payload:     map[string]interface{}{"path": relPath},
			})
			delete(w.pending, path)
		}
	}
	if len(toSend) == 0 {
		return
	}
	ctx2, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	if _, err := w.client.SendEventBatch(ctx2, toSend); err != nil {
		log.Printf("warn: failed to send %d file events: %v", len(toSend), err)
	}
	if w.onChanges != nil && len(relPaths) > 0 {
		w.onChanges(relPaths)
	}
}

func (w *Watcher) sendEvent(ctx context.Context, eventType, relPath string, extra map[string]interface{}) error {
	payload := map[string]interface{}{}
	if relPath != "" {
		payload["path"] = relPath
	}
	for k, v := range extra {
		payload[k] = v
	}
	event := api.BridgeEvent{
		EventType:   eventType,
		DeviceToken: w.cfg.DeviceToken,
		ProjectRoot: w.projectRoot,
		Payload:     payload,
	}
	ctx2, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	_, err := w.client.SendEvent(ctx2, event)
	return err
}

func (w *Watcher) addRecursive(root string) error {
	return filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil // skip unreadable paths
		}
		if !d.IsDir() {
			return nil
		}
		base := filepath.Base(path)
		if ignoreDirs[base] || strings.HasPrefix(base, ".") {
			return filepath.SkipDir
		}
		return w.fsw.Add(path)
	})
}

func (w *Watcher) shouldIgnore(path string) bool {
	ext := strings.ToLower(filepath.Ext(path))
	if ignoredExt[ext] {
		return true
	}
	for seg := range ignoreDirs {
		if strings.Contains(path, string(filepath.Separator)+seg+string(filepath.Separator)) {
			return true
		}
	}
	return false
}
