package workspace

import (
	"context"
	"fmt"
	"path/filepath"
	"strings"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/localserver"
	"github.com/prism-app/prism-bridge/internal/remotindex"
)

// ReportOpened notifies the local daemon and sends workspace_opened to the Prism API.
// Call daemon.EnsureRunning before this if the local watcher should start.
func ReportOpened(ctx context.Context, workspace, source string) error {
	workspace = NormalizePath(workspace)
	if workspace == "" {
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

	// Local notify starts the file watcher when the daemon is running.
	_ = hooks.NotifyWorkspace(localserver.DefaultPort, workspace, "workspace_opened", "")

	client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	resp, err := client.SendEvent(ctx, api.BridgeEvent{
		EventType:   "workspace_opened",
		DeviceToken: cfg.DeviceToken,
		ProjectRoot: workspace,
		Payload: map[string]interface{}{
			"name":   filepath.Base(workspace),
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
