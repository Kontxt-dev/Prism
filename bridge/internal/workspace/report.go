package workspace

import (
	"context"
	"fmt"
	"net/http"
	"path/filepath"
	"strings"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/remotindex"
)

// ReportOpened notifies the local daemon and sends workspace_opened to the Prism API.
// Call daemon.EnsureRunning before this if the local watcher should start.
func ReportOpened(ctx context.Context, workspacePath, source string) error {
	workspacePath = NormalizePath(workspacePath)
	if workspacePath == "" {
		return fmt.Errorf("workspace path is required")
	}
	if source == "" {
		source = "sync-workspace"
	}

	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if !cfg.IsLoggedIn() {
		return fmt.Errorf("not connected — run Connect in the Prism web app first")
	}

	if daemonRunning() {
		return hooks.NotifyWorkspace(3737, workspacePath, "workspace_opened", "")
	}

	client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	resp, err := client.SendEvent(ctx, api.BridgeEvent{
		EventType:   "workspace_opened",
		DeviceToken: cfg.DeviceToken,
		ProjectRoot: workspacePath,
		Payload: map[string]interface{}{
			"name":   filepath.Base(workspacePath),
			"source": source,
		},
	})
	if err != nil {
		return fmt.Errorf("send workspace event: %w", err)
	}
	remotindex.MaybeStartFromEvent(client, resp, nil)
	return nil
}

// NormalizePath converts Cursor-style paths (/C:/Users/...) to native form.
func NormalizePath(path string) string {
	path = strings.TrimSpace(path)
	if path == "" {
		return ""
	}
	if strings.HasPrefix(path, "/") && len(path) >= 3 && path[2] == ':' {
		// /C:/Users/... → C:/Users/...
		path = path[1:]
	}
	return filepath.Clean(path)
}

// ToRelative returns filePath relative to workspaceRoot, using forward slashes.
func ToRelative(workspaceRoot, filePath string) string {
	workspaceRoot = NormalizePath(workspaceRoot)
	filePath = NormalizePath(filePath)
	if workspaceRoot == "" || filePath == "" {
		return filepath.ToSlash(filePath)
	}
	rel, err := filepath.Rel(workspaceRoot, filePath)
	if err != nil {
		return filepath.ToSlash(filePath)
	}
	return filepath.ToSlash(rel)
}

func daemonRunning() bool {
	client := &http.Client{Timeout: 500 * time.Millisecond}
	resp, err := client.Get("http://127.0.0.1:3737/health")
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}
