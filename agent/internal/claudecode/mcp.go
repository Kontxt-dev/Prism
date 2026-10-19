package claudecode

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// Claude Code reads user-scope MCP servers from the top-level "mcpServers"
// key of ~/.claude.json (the same entry `claude mcp add --scope user` writes).
// That file also holds Claude Code's own state (projects, history, flags) and
// is rewritten by it constantly, so only our one key is touched: every other
// top-level value passes through as raw bytes, and the file is replaced
// atomically.
const mcpServerName = "prism"

func claudeJSONPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".claude.json"), nil
}

func readClaudeJSON() (map[string]json.RawMessage, os.FileMode, error) {
	path, err := claudeJSONPath()
	if err != nil {
		return nil, 0, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return map[string]json.RawMessage{}, 0o600, nil
		}
		return nil, 0, err
	}
	mode := os.FileMode(0o600)
	if info, err := os.Stat(path); err == nil {
		mode = info.Mode().Perm()
	}
	doc := map[string]json.RawMessage{}
	if len(bytes.TrimSpace(data)) > 0 {
		if err := json.Unmarshal(data, &doc); err != nil {
			return nil, 0, fmt.Errorf("~/.claude.json is not valid JSON: %w", err)
		}
	}
	return doc, mode, nil
}

func writeClaudeJSON(doc map[string]json.RawMessage, mode os.FileMode) error {
	path, err := claudeJSONPath()
	if err != nil {
		return err
	}
	// No HTML escaping: Claude Code's own values (prompts in history, URLs)
	// round-trip unchanged instead of "&" becoming a \u0026 escape.
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")
	if err := enc.Encode(doc); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), ".claude.json.prism-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name()) // no-op after a successful rename
	if _, err := tmp.Write(buf.Bytes()); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Chmod(tmp.Name(), mode); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), path)
}

// rawJSON marshals without HTML escaping, matching writeClaudeJSON.
func rawJSON(v any) (json.RawMessage, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return json.RawMessage(bytes.TrimRight(buf.Bytes(), "\n")), nil
}

func mcpServers(doc map[string]json.RawMessage) (map[string]json.RawMessage, error) {
	servers := map[string]json.RawMessage{}
	if raw, ok := doc["mcpServers"]; ok && len(raw) > 0 && string(raw) != "null" {
		if err := json.Unmarshal(raw, &servers); err != nil {
			return nil, fmt.Errorf("~/.claude.json mcpServers is not an object: %w", err)
		}
	}
	return servers, nil
}

// isOurServer reports whether an mcpServers entry runs our script, so a
// user's own server that happens to be named "prism" is never overwritten.
func isOurServer(raw json.RawMessage) bool {
	var entry struct {
		Command string   `json:"command"`
		Args    []string `json:"args"`
	}
	if json.Unmarshal(raw, &entry) != nil {
		return false
	}
	return strings.Contains(entry.Command, mcpMarker) || strings.Contains(strings.Join(entry.Args, " "), mcpMarker)
}

func registerMCPServer(python, scriptPath string) error {
	doc, mode, err := readClaudeJSON()
	if err != nil {
		return err
	}
	servers, err := mcpServers(doc)
	if err != nil {
		return err
	}
	if existing, ok := servers[mcpServerName]; ok && !isOurServer(existing) {
		return fmt.Errorf("an MCP server named %q already exists in ~/.claude.json; rename it to enable Prism's", mcpServerName)
	}
	// alwaysLoad: without it Claude Code defers the tools behind ToolSearch,
	// and in the owncast A/B the model never loaded them (0 prism calls).
	// PRISM_MCP_GENERATION bumps on every Enable so ~/.claude.json changes and
	// Claude Code is more likely to respawn the long-lived MCP child (stale
	// env/module was a source of intermittent 401 after re-pair).
	entry, err := rawJSON(map[string]any{
		"type":    "stdio",
		"command": python,
		"args":    []string{scriptPath},
		"env": map[string]string{
			"PRISM_MCP_GENERATION": strconv.FormatInt(time.Now().Unix(), 10),
		},
		"alwaysLoad": true,
	})
	if err != nil {
		return err
	}
	servers[mcpServerName] = entry
	if doc["mcpServers"], err = rawJSON(servers); err != nil {
		return err
	}
	return writeClaudeJSON(doc, mode)
}

func unregisterMCPServer() error {
	doc, mode, err := readClaudeJSON()
	if err != nil {
		return err
	}
	servers, err := mcpServers(doc)
	if err != nil {
		return err
	}
	existing, ok := servers[mcpServerName]
	if !ok || !isOurServer(existing) {
		return nil
	}
	delete(servers, mcpServerName)
	if doc["mcpServers"], err = rawJSON(servers); err != nil {
		return err
	}
	return writeClaudeJSON(doc, mode)
}

// IsMCPRegistered reports whether our server is in ~/.claude.json.
func IsMCPRegistered() bool {
	doc, _, err := readClaudeJSON()
	if err != nil {
		return false
	}
	servers, err := mcpServers(doc)
	if err != nil {
		return false
	}
	existing, ok := servers[mcpServerName]
	return ok && isOurServer(existing)
}
