// Package mcp writes the Cursor .mcp.json config file.
//
// Cursor reads ~/.cursor/mcp.json (global) on all platforms, including Windows.
// Some builds also read under Cursor's globalStorage/cursor.mcp/ — we write both.
package mcp

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

// MCPConfig is the shape Cursor expects in mcp.json.
type MCPConfig struct {
	MCPServers map[string]MCPServer `json:"mcpServers"`
}

// MCPServer represents one MCP server entry (HTTP transport).
type MCPServer struct {
	URL     string            `json:"url"`
	Headers map[string]string `json:"headers,omitempty"`
}

// GlobalConfigPath returns the primary Cursor MCP config path (~/.cursor/mcp.json).
func GlobalConfigPath() (string, error) {
	paths, err := globalConfigPaths()
	if err != nil {
		return "", err
	}
	return paths[0], nil
}

// globalConfigPaths returns every known global MCP config location, primary first.
func globalConfigPaths() ([]string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return nil, fmt.Errorf("home dir: %w", err)
	}

	paths := []string{filepath.Join(home, ".cursor", "mcp.json")}

	switch runtime.GOOS {
	case "windows":
		if appData := os.Getenv("APPDATA"); appData != "" {
			paths = append(paths,
				filepath.Join(appData, "Cursor", "User", "globalStorage", "cursor.mcp", "mcp.json"),
				// Legacy bridge path — read for migration, still written so old installs pick up fixes.
				filepath.Join(appData, "Cursor", "User", "globalStorage", "mcp.json"),
			)
		}
	case "darwin":
		paths = append(paths, filepath.Join(
			home, "Library", "Application Support", "Cursor", "User", "globalStorage", "cursor.mcp", "mcp.json",
		))
	default:
		configRoot := os.Getenv("XDG_CONFIG_HOME")
		if configRoot == "" {
			configRoot = filepath.Join(home, ".config")
		}
		paths = append(paths, filepath.Join(
			configRoot, "Cursor", "User", "globalStorage", "cursor.mcp", "mcp.json",
		))
	}

	return dedupePaths(paths), nil
}

func dedupePaths(paths []string) []string {
	seen := make(map[string]struct{}, len(paths))
	out := make([]string, 0, len(paths))
	for _, p := range paths {
		clean := filepath.Clean(p)
		if _, ok := seen[clean]; ok {
			continue
		}
		seen[clean] = struct{}{}
		out = append(out, clean)
	}
	return out
}

func readMergedConfig(paths []string) MCPConfig {
	merged := MCPConfig{MCPServers: make(map[string]MCPServer)}
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil || len(strings.TrimSpace(string(data))) == 0 {
			continue
		}
		if !json.Valid(data) {
			continue
		}
		var partial MCPConfig
		if err := json.Unmarshal(data, &partial); err != nil {
			continue
		}
		for name, server := range partial.MCPServers {
			merged.MCPServers[name] = server
		}
	}
	if merged.MCPServers == nil {
		merged.MCPServers = make(map[string]MCPServer)
	}
	return merged
}

func writeConfigToPaths(paths []string, cfg MCPConfig) error {
	if len(paths) == 0 {
		return fmt.Errorf("no mcp config paths")
	}

	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return fmt.Errorf("marshal mcp config: %w", err)
	}

	if err := writeConfigFile(paths[0], data); err != nil {
		return err
	}
	for _, path := range paths[1:] {
		_ = writeConfigFile(path, data)
	}
	return nil
}

func writeConfigFile(path string, data []byte) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return fmt.Errorf("mkdir %s: %w", filepath.Dir(path), err)
	}
	if err := os.WriteFile(path, data, 0o644); err != nil {
		return fmt.Errorf("write %s: %w", path, err)
	}
	return nil
}

// PrimaryConfigStatus returns whether the Prism MCP entry exists in the primary config file.
func PrimaryConfigStatus() (path string, ok bool) {
	path, err := GlobalConfigPath()
	if err != nil {
		return "", false
	}
	data, err := os.ReadFile(path)
	if err != nil || len(strings.TrimSpace(string(data))) == 0 {
		return path, false
	}
	var cfg MCPConfig
	if err := json.Unmarshal(data, &cfg); err != nil {
		return path, false
	}
	srv, exists := cfg.MCPServers["prism"]
	return path, exists && strings.TrimSpace(srv.URL) != ""
}

// WriteGlobal writes (or updates) the Prism entry in all global mcp.json locations.
func WriteGlobal(mcpURL, deviceToken string) error {
	paths, err := globalConfigPaths()
	if err != nil {
		return err
	}

	existing := readMergedConfig(paths)
	existing.MCPServers["prism"] = MCPServer{
		URL: mcpURL,
		Headers: map[string]string{
			"X-Prism-Token": deviceToken,
		},
	}

	return writeConfigToPaths(paths, existing)
}

// RemoveGlobal removes the Prism entry from all global mcp.json locations.
func RemoveGlobal() error {
	paths, err := globalConfigPaths()
	if err != nil {
		return err
	}

	existing := readMergedConfig(paths)
	delete(existing.MCPServers, "prism")

	return writeConfigToPaths(paths, existing)
}
