package daemon

import (
	"context"
	"fmt"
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
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/localserver"
	"github.com/prism-app/prism-bridge/internal/logging"
	"github.com/prism-app/prism-bridge/internal/mcp"
	"github.com/prism-app/prism-bridge/internal/outbox"
	"github.com/prism-app/prism-bridge/internal/pending"
	"github.com/prism-app/prism-bridge/internal/remotindex"
	"github.com/prism-app/prism-bridge/internal/watcher"
	"github.com/prism-app/prism-bridge/internal/workspace"
)

const (
	workspaceDedupeWindow = 30 * time.Second
	bridgeVersion         = "0.2.0"
)

// Run starts the background daemon.
func Run(ctx context.Context) error {
	ctx, cancel := signal.NotifyContext(ctx, syscall.SIGINT, syscall.SIGTERM)
	defer cancel()

	closeLogs, logPath, logErr := logging.SetupFileLogging()
	if logErr != nil {
		log.Printf("warn: could not open log file: %v", logErr)
	} else {
		defer closeLogs()
	}
	logging.InitDiagnostics(bridgeVersion, logPath, logging.HookLogPath())
	logging.LogSessionStart(bridgeVersion, logPath)

	wsMgr, err := workspace.New()
	if err != nil {
		log.Printf("workspace manager init failed: %v (continuing without persistence)", err)
		wsMgr, _ = workspace.New()
	}
	if root := wsMgr.Active(); root != "" {
		logging.SetActiveWorkspace(root)
		log.Printf("daemon: persisted workspace=%s (local watcher only — not reporting to API until Cursor opens it)", root)
	}

	var lastWorkspaceEvent sync.Map

	buildClient := func() *api.Client {
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			return nil
		}
		return api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	}

	var ob *outbox.Outbox
	if client := buildClient(); client != nil {
		ob, err = outbox.New(client)
		if err != nil {
			log.Printf("outbox init failed: %v", err)
		}
	}

	refreshIntegrationStatus := func() {
		cfg, _ := config.Load()
		paired := cfg != nil && cfg.IsLoggedIn()
		logging.SetPaired(paired)
		logging.SetHooksInstalled(hooks.IsInstalled())
		if paired {
			mcpPath, mcpOK := mcp.PrimaryConfigStatus()
			logging.SetMCPConfigured(mcpOK, mcpPath, fmt.Sprintf("%s/mcp", cfg.APIBase()))
			log.Printf("integration: paired=%v hooks=%v mcp=%v path=%s", paired, hooks.IsInstalled(), mcpOK, mcpPath)
		} else {
			log.Printf("integration: not paired — hooks=%v", hooks.IsInstalled())
		}
	}
	refreshIntegrationStatus()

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

	sendEvent := func(eventType, workspaceRoot string, payload map[string]interface{}) {
		workspaceRoot = workspace.NormalizePath(workspaceRoot)
		cfg, _ := config.Load()
		if cfg == nil || !cfg.IsLoggedIn() {
			if err := pending.Enqueue(eventType, workspaceRoot, payload); err != nil {
				log.Printf("pending enqueue failed: %v", err)
				logging.RecordEventSent(eventType, err)
			} else {
				log.Printf("event queued (not paired): %s %s source=%v", eventType, workspaceRoot, payload["source"])
				logging.RecordEventSent(eventType, nil)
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
			logging.RecordEventSent(eventType, sendErr)
			if ob == nil {
				ob, _ = outbox.New(client)
			}
			if ob != nil {
				_ = ob.Enqueue(event)
				ob.FlushNow(ctx)
			}
		} else {
			log.Printf("event sent: type=%s workspace=%s source=%v", eventType, workspaceRoot, payload["source"])
			logging.RecordEventSent(eventType, nil)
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
			if event == "" {
				return "workspace_opened"
			}
			return event
		}
	}

	shouldSendToBackend := func(bridgeEvent, source string) bool {
		switch source {
		case "cursor_live", "bridge_sync", "web_sync", "ui_sync", "sync-workspace":
			return true
		default:
			// Never fake "Cursor is open" from daemon restart / pair restore.
			if bridgeEvent == "workspace_opened" {
				return false
			}
			// File events only from live Cursor hooks.
			return source == "cursor_live"
		}
	}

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

	srv := localserver.New(localserver.DefaultPort, localserver.DefaultAllowedOrigins(), func() {
		flushPending()
		refreshIntegrationStatus()
	}).
		WithNotifyHandler(func(ev localserver.NotifyEvent) {
			workspacePath := workspace.NormalizePath(ev.Workspace)
			prevRoot := wsMgr.Active()

			if err := wsMgr.SetActive(workspacePath); err != nil {
				log.Printf("workspace manager: SetActive: %v", err)
			}
			logging.SetActiveWorkspace(workspacePath)

			bridgeEvent := mapBridgeEvent(ev.Event)
			if ev.Hook != "" && bridgeEvent == "workspace_opened" && ev.Event != "workspace_opened" {
				bridgeEvent = mapBridgeEvent(ev.Hook)
			}

			relPath := ""
			if ev.FilePath != "" {
				relPath = workspace.ToRelative(workspacePath, ev.FilePath)
			}

			if workspacePath != prevRoot {
				startWatcher(workspacePath)
			}

			source := ev.Source
			if source == "" {
				if ev.Hook != "" {
					source = "cursor_live"
				} else {
					source = "bridge_internal"
				}
			}

			payload := map[string]interface{}{
				"name":   lastSegment(workspacePath),
				"source": source,
			}
			if relPath != "" {
				payload["path"] = relPath
			}
			if ev.Hook != "" {
				payload["hook"] = ev.Hook
			}

			if !shouldSendToBackend(bridgeEvent, source) {
				log.Printf(
					"notify: local-only source=%s hook=%s event=%s workspace=%s (not sent to API)",
					source, ev.Hook, bridgeEvent, workspacePath,
				)
				return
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

	// Restore local file watcher only — do NOT tell the API Cursor has this workspace open.
	if root := wsMgr.Active(); root != "" {
		log.Printf("daemon: restoring local watcher for %s", root)
		startWatcher(root)
	}

	flushPending()

	go runHeartbeat(ctx, buildClient, wsMgr, flushPending)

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
		logging.RecordHeartbeat(err)
		if err != nil {
			log.Printf("heartbeat: %v", err)
			continue
		}
		log.Printf("heartbeat: ok project_id=%s index_requests=%d", state.ProjectID, len(state.IndexRequests))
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
