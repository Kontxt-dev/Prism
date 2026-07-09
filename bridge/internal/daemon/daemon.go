package daemon

import (
	"context"
	"log"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/localserver"
	"github.com/prism-app/prism-bridge/internal/logging"
	"github.com/prism-app/prism-bridge/internal/outbox"
	"github.com/prism-app/prism-bridge/internal/pending"
	"github.com/prism-app/prism-bridge/internal/remotindex"
	"github.com/prism-app/prism-bridge/internal/watcher"
	"github.com/prism-app/prism-bridge/internal/workspace"
)

const workspaceDedupeWindow = 30 * time.Second

// Run starts the background daemon:
//   - Local pair server on :3737 (handles /pair, /health, /v1/notify)
//   - Heartbeat loop (every 30 s)
//   - Outbox flush loop (reliable event delivery)
//   - fsnotify watcher for the active workspace
func Run(ctx context.Context) error {
	ctx, cancel := signal.NotifyContext(ctx, syscall.SIGINT, syscall.SIGTERM)
	defer cancel()

	// Always write logs to ~/.prism/logs so Windows users never need PowerShell.
	closeLogs, logPath, logErr := logging.SetupFileLogging()
	if logErr != nil {
		log.Printf("warn: could not open log file: %v", logErr)
	} else {
		defer closeLogs()
		log.Printf("daemon starting (logs: %s)", logPath)
	}

	wsMgr, err := workspace.New()
	if err != nil {
		log.Printf("workspace manager init failed: %v (continuing without persistence)", err)
		wsMgr, _ = workspace.New()
	}

	var lastWorkspaceEvent sync.Map // workspace root → time.Time

	// Build API client (may not be logged in yet; reloaded per-call)
	buildClient := func() *api.Client {
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			return nil
		}
		return api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	}

	// Outbox for reliable delivery
	var ob *outbox.Outbox
	if client := buildClient(); client != nil {
		ob, err = outbox.New(client)
		if err != nil {
			log.Printf("outbox init failed: %v", err)
		}
	}

	flushPending := func() {
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			return
		}
		client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
		if n := pending.Flush(client, cfg.DeviceToken); n > 0 {
			log.Printf("daemon: flushed %d pending event(s)", n)
		}
	}

	// sendEvent tries direct delivery first, falls back to outbox or pending queue
	sendEvent := func(eventType, workspaceRoot string, payload map[string]interface{}) {
		workspaceRoot = workspace.NormalizePath(workspaceRoot)
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			if err := pending.Enqueue(eventType, workspaceRoot, payload); err != nil {
				log.Printf("pending enqueue failed: %v", err)
			} else {
				log.Printf("event queued (not paired): %s %s", eventType, workspaceRoot)
			}
			return
		}
		client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
		event := api.BridgeEvent{
			EventType:   eventType,
			DeviceToken: cfg.DeviceToken,
			ProjectRoot: workspaceRoot,
			Payload:     payload,
		}
		tCtx, tCancel := context.WithTimeout(ctx, 10*time.Second)
		defer tCancel()
		resp, sendErr := client.SendEvent(tCtx, event)
		if sendErr != nil {
			log.Printf("event send failed, queueing: %v", sendErr)
			if ob == nil {
				ob, _ = outbox.New(client)
			}
			if ob != nil {
				_ = ob.Enqueue(event)
				ob.FlushNow(ctx)
			}
		} else {
			remotindex.MaybeStartFromEvent(client, resp, wsMgr)
		}
	}

	shouldSendWorkspace := func(root string) bool {
		now := time.Now()
		if v, ok := lastWorkspaceEvent.Load(root); ok {
			if now.Sub(v.(time.Time)) < workspaceDedupeWindow {
				return false
			}
		}
		lastWorkspaceEvent.Store(root, now)
		return true
	}

	mapBridgeEvent := func(event string) string {
		switch event {
		case "file_changed", "afterFileSave", "afterFileEdit", "afterTabFileEdit":
			return "file_changed"
		case "file_opened", "beforeReadFile", "beforeTabFileRead":
			return "file_opened"
		case "workspace_opened", "workspaceOpen":
			return "workspace_opened"
		default:
			return "workspace_opened"
		}
	}

	// Watcher management
	var activeWatcher *watcher.Watcher
	var watcherCancel context.CancelFunc

	startWatcher := func(root string) {
		if watcherCancel != nil {
			watcherCancel()
		}
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			log.Printf("daemon: watcher skipped (not paired) for %s", root)
			return
		}
		wCtx, wCancel := context.WithCancel(ctx)
		watcherCancel = wCancel
		w, watchErr := watcher.New(cfg, root)
		if watchErr != nil {
			log.Printf("watcher create failed for %s: %v", root, watchErr)
			return
		}
		w.SetOnChanges(func(paths []string, deleted []string) {
			client := buildClient()
			if client != nil {
				remotindex.PushChangesForWorkspace(ctx, client, wsMgr, root, paths, deleted)
			}
		})
		activeWatcher = w
		go func() {
			if runErr := w.Start(wCtx); runErr != nil {
				log.Printf("watcher stopped: %v", runErr)
			}
		}()
		log.Printf("daemon: watching workspace %s", root)
	}

	// Local server with notify handler
	srv := localserver.New(localserver.DefaultPort, localserver.DefaultAllowedOrigins(), flushPending).
		WithNotifyHandler(func(workspacePath, event, filePath string) {
			workspacePath = workspace.NormalizePath(workspacePath)
			prevRoot := wsMgr.Active()

			if err := wsMgr.SetActive(workspacePath); err != nil {
				log.Printf("workspace manager: SetActive: %v", err)
			}

			bridgeEvent := mapBridgeEvent(event)
			relPath := ""
			if filePath != "" {
				relPath = workspace.ToRelative(workspacePath, filePath)
			}

			if workspacePath != prevRoot {
				startWatcher(workspacePath)
			}

			payload := map[string]interface{}{
				"name":   lastSegment(workspacePath),
				"source": "cursor_hook",
			}
			if relPath != "" {
				payload["path"] = relPath
			}
			if event != "" && event != bridgeEvent {
				payload["hook"] = event
			}

			if bridgeEvent == "workspace_opened" {
				if !shouldSendWorkspace(workspacePath) {
					log.Printf("daemon: deduped workspace_opened for %s", workspacePath)
					return
				}
			}

			sendEvent(bridgeEvent, workspacePath, payload)

			if bridgeEvent == "file_changed" && relPath != "" {
				if client := buildClient(); client != nil {
					remotindex.PushChangesForWorkspace(ctx, client, wsMgr, workspacePath, []string{relPath}, nil)
				}
			}
		})

	errCh := make(chan error, 1)
	go func() {
		errCh <- srv.ListenAndServe(ctx)
	}()

	// Restart watcher for persisted workspace on daemon startup
	if root := wsMgr.Active(); root != "" {
		log.Printf("daemon: restoring watcher for %s", root)
		startWatcher(root)
		sendEvent("workspace_opened", root, map[string]interface{}{
			"name":   lastSegment(root),
			"source": "daemon_restart",
		})
	}

	flushPending()

	go runHeartbeat(ctx, buildClient, wsMgr, flushPending)

	// Start outbox loop
	if ob != nil {
		go ob.Run(ctx)
	}

	select {
	case <-ctx.Done():
		if activeWatcher != nil {
			activeWatcher.Stop()
		}
		return nil
	case err := <-errCh:
		return err
	}
}

func runHeartbeat(ctx context.Context, buildClient func() *api.Client, store remotindex.ProjectIDStore, flushPending func()) {
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}

		client := buildClient()
		if client == nil {
			continue
		}
		flushPending()
		hCtx, hCancel := context.WithTimeout(ctx, 15*time.Second)
		state, err := client.Heartbeat(hCtx)
		hCancel()
		if err != nil {
			log.Printf("heartbeat: %v", err)
			continue
		}
		remotindex.MaybeStartFromHeartbeat(client, state, store)
	}
}

// EnsureRunning starts the daemon in the background if not already listening.
func EnsureRunning() error {
	if localserver.IsRunning(localserver.DefaultPort) {
		return nil
	}
	exe, err := resolveDaemonBinary()
	if err != nil {
		return err
	}

	cmd := exec.Command(exe, "daemon")
	detach(cmd)
	return cmd.Start()
}

// resolveDaemonBinary prefers the installed copy in ~/.prism/bin over the temp bootstrap path.
func resolveDaemonBinary() (string, error) {
	name := "prism-bridge"
	if runtime.GOOS == "windows" {
		name = "prism-bridge.exe"
	}
	home, err := os.UserHomeDir()
	if err == nil {
		installed := filepath.Join(home, ".prism", "bin", name)
		if _, statErr := os.Stat(installed); statErr == nil {
			return installed, nil
		}
	}
	return os.Executable()
}

func lastSegment(path string) string {
	for i := len(path) - 1; i >= 0; i-- {
		if path[i] == '/' || path[i] == '\\' {
			return path[i+1:]
		}
	}
	return path
}
