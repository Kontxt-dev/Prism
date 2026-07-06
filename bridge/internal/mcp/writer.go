// Package mcp writes the Cursor .mcp.json config file.
//
// Cursor reads ~/.cursor/mcp.json (global) or <workspace>/.cursor/mcp.json
// (workspace-scoped). We write to the global path so it works across all
// projects without re-writing per-workspace.
package mcp

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
)

// MCPConfig is the shape Cursor expects in mcp.json.
type MCPConfig struct {
	MCPServers map[string]MCPServer `json:"mcpServers"`
}

// MCPServer represents one MCP server entry.
type MCPServer struct {
	URL     string            `json:"url"`
	Headers map[string]string `json:"headers,omitempty"`
}

// GlobalConfigPath returns the path to ~/.cursor/mcp.json.
func GlobalConfigPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("home dir: %w", err)
	}
	switch runtime.GOOS {
	case "windows":
		appData := os.Getenv("APPDATA")
		if appData != "" {
			return filepath.Join(appData, "Cursor", "User", "globalStorage", "mcp.json"), nil
		}
	}
	return filepath.Join(home, ".cursor", "mcp.json"), nil
}

// WriteGlobal writes (or updates) the Prism entry in the global mcp.json.
func WriteGlobal(mcpURL, deviceToken string) error {
	path, err := GlobalConfigPath()
	if err != nil {
		return err
	}

	// Read existing config so we don't clobber other MCP servers
	existing := MCPConfig{MCPServers: make(map[string]MCPServer)}
	if data, err := os.ReadFile(path); err == nil {
		_ = json.Unmarshal(data, &existing)
	}
	if existing.MCPServers == nil {
		existing.MCPServers = make(map[string]MCPServer)
	}

	existing.MCPServers["prism"] = MCPServer{
		URL: mcpURL,
		Headers: map[string]string{
			"X-Prism-Token": deviceToken,
		},
	}

	data, err := json.MarshalIndent(existing, "", "  ")
	if err != nil {
		return fmt.Errorf("marshal mcp config: %w", err)
	}

	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return fmt.Errorf("mkdir %s: %w", filepath.Dir(path), err)
	}
	return os.WriteFile(path, data, 0o644)
}

// RemoveGlobal removes the Prism entry from the global mcp.json.
func RemoveGlobal() error {
	path, err := GlobalConfigPath()
	if err != nil {
		return err
	}
	existing := MCPConfig{MCPServers: make(map[string]MCPServer)}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil // nothing to remove
	}
	_ = json.Unmarshal(data, &existing)
	delete(existing.MCPServers, "prism")

	updated, _ := json.MarshalIndent(existing, "", "  ")
	return os.WriteFile(path, updated, 0o644)
}
