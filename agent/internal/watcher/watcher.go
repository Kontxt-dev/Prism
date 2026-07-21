package watcher

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/fsnotify/fsnotify"
)

type Handler func(rootPath string)

type Watcher struct {
	mu       sync.Mutex
	watcher  *fsnotify.Watcher
	root     string
	handler  Handler
	debounce time.Duration
	timer    *time.Timer
	stopCh   chan struct{}
	stopOnce sync.Once
}

var ignoredDirs = map[string]struct{}{
	".git": {}, ".hg": {}, ".svn": {}, "node_modules": {}, "__pycache__": {},
	".venv": {}, "venv": {}, "dist": {}, "build": {}, ".next": {}, "target": {},
	".idea": {}, ".cursor": {}, "coverage": {}, ".pytest_cache": {},
	".mypy_cache": {}, ".ruff_cache": {},
}

var codeExt = map[string]bool{
	".py": true, ".go": true, ".js": true, ".jsx": true, ".ts": true, ".tsx": true,
	".rs": true, ".java": true, ".rb": true, ".php": true, ".c": true, ".h": true,
	".cpp": true, ".cc": true, ".hpp": true, ".cs": true, ".kt": true, ".kts": true,
	".scala": true,
}

func New(root string, handler Handler) (*Watcher, error) {
	fs, err := fsnotify.NewWatcher()
	if err != nil {
		return nil, err
	}
	return &Watcher{
		watcher:  fs,
		root:     root,
		handler:  handler,
		debounce: 30 * time.Second,
		stopCh:   make(chan struct{}),
	}, nil
}

func (w *Watcher) Start() error {
	if err := w.addTree(w.root); err != nil {
		return err
	}
	go w.loop()
	return nil
}

func (w *Watcher) Stop() {
	w.stopOnce.Do(func() {
		w.mu.Lock()
		if w.timer != nil {
			w.timer.Stop()
		}
		w.mu.Unlock()
		close(w.stopCh)
		_ = w.watcher.Close()
	})
}

func (w *Watcher) addTree(root string) error {
	return filepath.WalkDir(root, func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			if path == root {
				return walkErr
			}
			return nil
		}
		if !entry.IsDir() {
			return nil
		}
		if path != root {
			if _, ignored := ignoredDirs[entry.Name()]; ignored {
				return filepath.SkipDir
			}
		}
		if err := w.watcher.Add(path); err != nil {
			if path == root {
				return err
			}
			return nil
		}
		return nil
	})
}

func (w *Watcher) loop() {
	for {
		select {
		case <-w.stopCh:
			return
		case event, ok := <-w.watcher.Events:
			if !ok {
				return
			}
			if event.Op&(fsnotify.Write|fsnotify.Create|fsnotify.Remove|fsnotify.Rename) == 0 {
				continue
			}
			if event.Op&fsnotify.Create != 0 {
				if info, err := os.Stat(event.Name); err == nil && info.IsDir() {
					_ = w.addTree(event.Name)
				}
			}
			if codeExt[strings.ToLower(filepath.Ext(event.Name))] {
				w.schedule()
			}
		case <-w.watcher.Errors:
		}
	}
}

func (w *Watcher) schedule() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.timer != nil {
		w.timer.Stop()
	}
	w.timer = time.AfterFunc(w.debounce, func() {
		if w.handler != nil {
			w.handler(w.root)
		}
	})
}
