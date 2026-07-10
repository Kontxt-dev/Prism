package watcher

import (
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
		debounce: 3 * time.Second,
		stopCh:   make(chan struct{}),
	}, nil
}

func (w *Watcher) Start() error {
	if err := w.watcher.Add(w.root); err != nil {
		return err
	}
	go w.loop()
	return nil
}

func (w *Watcher) Stop() {
	close(w.stopCh)
	_ = w.watcher.Close()
}

func (w *Watcher) loop() {
	codeExt := map[string]bool{
		".py": true, ".go": true, ".js": true, ".ts": true, ".tsx": true,
		".rs": true, ".java": true, ".rb": true, ".php": true, ".c": true, ".cpp": true,
	}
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
			for ext := range codeExt {
				if len(event.Name) >= len(ext) && event.Name[len(event.Name)-len(ext):] == ext {
					w.schedule()
					break
				}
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
