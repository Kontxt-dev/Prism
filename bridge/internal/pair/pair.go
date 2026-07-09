// Package pair completes the Prism device-flow pairing (exchange code → token → MCP).
package pair

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/mcp"
	"github.com/prism-app/prism-bridge/internal/pending"
)

// Result is returned after a successful pairing.
type Result struct {
	DeviceName string
	MCPPath    string
	APIURL     string
}

// Complete exchanges the pairing code, saves config, writes Cursor MCP config, and registers.
func Complete(ctx context.Context, pairingCode, apiURL string) (*Result, error) {
	pairingCode = normalizeCode(pairingCode)
	if len(pairingCode) != 9 {
		return nil, fmt.Errorf("pairing code must be XXXX-XXXX")
	}
	if apiURL == "" {
		apiURL = "http://localhost:8000"
	}

	deviceName, _ := os.Hostname()
	if deviceName == "" {
		deviceName = fmt.Sprintf("my-%s-machine", runtime.GOOS)
	}

	client := api.NewClient(apiURL)
	resp, err := client.ExchangePairingCode(ctx, api.PairExchangeRequest{
		PairingCode:   pairingCode,
		DeviceName:    deviceName,
		ConnectorSlug: "cursor",
	})
	if err != nil {
		return nil, fmt.Errorf("exchange failed: %w", err)
	}

	cfg := &config.Config{
		APIBaseURL:  apiURL,
		DeviceToken: resp.DeviceToken,
		MachineName: deviceName,
	}
	if err := cfg.Save(); err != nil {
		return nil, fmt.Errorf("save config: %w", err)
	}

	mcpURL := fmt.Sprintf("%s/mcp", apiURL)
	if err := mcp.WriteGlobal(mcpURL, resp.DeviceToken); err != nil {
		return nil, fmt.Errorf("write mcp config: %w", err)
	}

	authClient := api.NewClient(apiURL).WithToken(resp.DeviceToken)
	if err := authClient.Register(ctx, api.RegisterRequest{
		DeviceToken:   resp.DeviceToken,
		DeviceName:    deviceName,
		ConnectorSlug: "cursor",
	}); err != nil {
		return nil, fmt.Errorf("register: %w", err)
	}

	// Flush events queued before pairing.
	pending.Flush(authClient, resp.DeviceToken)

	// Re-report persisted workspace after reconnect so the dashboard updates.
	if root := persistedWorkspaceRoot(); root != "" {
		_, _ = authClient.SendEvent(ctx, api.BridgeEvent{
			EventType:   "workspace_opened",
			DeviceToken: resp.DeviceToken,
			ProjectRoot: root,
			Payload: map[string]interface{}{
				"name":   filepath.Base(root),
				"source": "pair_restore",
			},
		})
	}

	mcpPath, _ := mcp.GlobalConfigPath()
	return &Result{
		DeviceName: deviceName,
		MCPPath:    mcpPath,
		APIURL:     apiURL,
	}, nil
}

func normalizeCode(code string) string {
	return strings.ToUpper(strings.TrimSpace(code))
}

func persistedWorkspaceRoot() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	data, err := os.ReadFile(filepath.Join(home, ".config", "prism", "workspace_state.json"))
	if err != nil {
		return ""
	}
	var state struct {
		ActiveRoot string `json:"active_root"`
	}
	if err := json.Unmarshal(data, &state); err != nil {
		return ""
	}
	return strings.TrimSpace(state.ActiveRoot)
}
