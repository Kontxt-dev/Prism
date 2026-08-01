package integrations

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/prism-app/prism-agent/internal/store"
)

const prismHookMarker = ".prism/hooks"

const cursorRuleBody = `---
alwaysApply: true
---

Prism MCP: call prism_context FIRST on codebase questions.

Contract rules (Caveman+Ponytail):
1. Use returned formatted_prompt as execution contract.
2. Locate/fix: evidence-first; cite paths; fail loud if thin.
3. Implement: Ponytail ladder; invent files only on CREATE; MODIFY=emit/wire only.
4. After strong pack: Read/Edit CHANGE SET / cited paths before Grep/Glob/Task.
5. If prism_context tool errors: retry once; if still empty, fail-open explore.
6. After a HEAVY ARCHITECT / implement contract: do NOT call prism_context again with a locate rewrite of the same task — Read CHANGE SET first; re-call only for a new user question or empty/failed pack.
7. Terse status; code exact. If Prism empty/off → answer normally.
`

const claudeMdSnippet = `# Prism Context

Prism injects an execution contract (UserPromptSubmit). Slim pointer = pack unchanged for same topic.

- Follow contract kind (locate/fix vs implement)
- Cite paths; Read/Edit MODIFY/LOCALIZE/CREATE / CHANGE SET first
- Implement: Ponytail; CREATE-only for new modules; MODIFY=emit
- Caveman: terse; code exact
- Thin pack → say so; call prism_context to refresh
- If prism_context errors: retry once; if empty, fail-open explore
- After heavy implement contract: do NOT re-call prism_context with a locate rewrite of the same task
`

func ResolveBinary(name string) (string, error) {
	// Prefer ~/.prism/bin (stable path written by Enable / packaging helpers).
	if dir, err := store.PrismDir(); err == nil {
		binDir := filepath.Join(dir, "bin")
		for _, c := range []string{filepath.Join(binDir, name), filepath.Join(binDir, name+".exe")} {
			if st, err := os.Stat(c); err == nil && !st.IsDir() {
				return c, nil
			}
		}
	}
	// Prefer binary next to the running executable (release layout).
	exe, err := os.Executable()
	if err == nil {
		dir := filepath.Dir(exe)
		candidates := []string{
			filepath.Join(dir, name),
			filepath.Join(dir, name+".exe"),
		}
		for _, c := range candidates {
			if st, err := os.Stat(c); err == nil && !st.IsDir() {
				return c, nil
			}
		}
	}
	pathEnv := os.Getenv("PATH")
	for _, dir := range filepath.SplitList(pathEnv) {
		for _, c := range []string{filepath.Join(dir, name), filepath.Join(dir, name+".exe")} {
			if st, err := os.Stat(c); err == nil && !st.IsDir() {
				return c, nil
			}
		}
	}
	return "", fmt.Errorf("%s binary not found — build prism-agent and prism-mcp next to Prism Agent (or into ~/.prism/bin)", name)
}

// InstallBridgeBinaries copies companion CLI/MCP binaries next to the agent into ~/.prism/bin.
func InstallBridgeBinaries() error {
	prismDir, err := store.PrismDir()
	if err != nil {
		return err
	}
	binDir := filepath.Join(prismDir, "bin")
	if err := os.MkdirAll(binDir, 0o755); err != nil {
		return err
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	srcDir := filepath.Dir(exe)
	names := []string{"prism-mcp", "prism-agent"}
	if runtime.GOOS == "windows" {
		names = []string{"prism-mcp.exe", "prism-agent.exe"}
	}
	copied := 0
	for _, name := range names {
		src := filepath.Join(srcDir, name)
		if _, err := os.Stat(src); err != nil {
			continue
		}
		dst := filepath.Join(binDir, name)
		in, err := os.ReadFile(src)
		if err != nil {
			continue
		}
		if err := os.WriteFile(dst, in, 0o755); err != nil {
			return err
		}
		copied++
	}
	if copied == 0 {
		return fmt.Errorf("no prism-mcp/prism-agent binaries found beside %s — include them in the agent release zip", filepath.Base(exe))
	}
	return nil
}

func EnableCursor() (string, error) {
	_ = InstallBridgeBinaries()
	mcpBin, err := ResolveBinary("prism-mcp")
	if err != nil {
		return "", err
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	prismDir, err := store.PrismDir()
	if err != nil {
		return "", err
	}
	hooksDir := filepath.Join(prismDir, "hooks")
	if err := os.MkdirAll(hooksDir, 0o755); err != nil {
		return "", err
	}

	cursorDir := filepath.Join(home, ".cursor")
	if err := os.MkdirAll(cursorDir, 0o755); err != nil {
		return "", err
	}
	rulesDir := filepath.Join(cursorDir, "rules")
	if err := os.MkdirAll(rulesDir, 0o755); err != nil {
		return "", err
	}
	if err := os.WriteFile(filepath.Join(rulesDir, "prism.mdc"), []byte(cursorRuleBody), 0o644); err != nil {
		return "", err
	}
	mcpPath := filepath.Join(cursorDir, "mcp.json")
	cmd, args, err := mcpLaunchSpec(mcpBin)
	if err != nil {
		return "", err
	}
	if err := upsertMCPServer(mcpPath, "prism", cmd, args, map[string]string{"PRISM_PROVIDER": "cursor"}); err != nil {
		return "", err
	}

	beforePath := filepath.Join(hooksDir, "cursor-before-submit.js")
	pretoolPath := filepath.Join(hooksDir, "cursor-pretool.js")
	if err := writeCursorBeforeSubmitHook(beforePath); err != nil {
		return "", err
	}
	if err := writeCursorPretoolHook(pretoolPath); err != nil {
		return "", err
	}
	if err := upsertCursorHooks(filepath.Join(cursorDir, "hooks.json"), beforePath, pretoolPath); err != nil {
		return "", err
	}

	s, _ := store.LoadSettings()
	s.CursorEnabled = true
	_ = store.SaveSettings(s)
	return "Cursor enabled. Restart Cursor once for MCP/hooks to load.", nil
}

func DisableCursor() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	_ = removeMCPServer(filepath.Join(home, ".cursor", "mcp.json"), "prism")
	_ = os.Remove(filepath.Join(home, ".cursor", "rules", "prism.mdc"))
	_ = removeCursorPrismHooks(filepath.Join(home, ".cursor", "hooks.json"))
	s, _ := store.LoadSettings()
	s.CursorEnabled = false
	_ = store.SaveSettings(s)
	return "Cursor Prism integration disabled.", nil
}

func EnableClaudeCode() (string, error) {
	_ = InstallBridgeBinaries()
	mcpBin, err := ResolveBinary("prism-mcp")
	if err != nil {
		return "", err
	}
	agentBin, err := ResolveBinary("prism-agent")
	if err != nil {
		return "", fmt.Errorf("prism-agent CLI binary not found: %w", err)
	}

	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	prismDir, err := store.PrismDir()
	if err != nil {
		return "", err
	}
	hooksDir := filepath.Join(prismDir, "hooks")
	if err := os.MkdirAll(hooksDir, 0o755); err != nil {
		return "", err
	}

	injectPath := filepath.Join(hooksDir, "prism-inject.js")
	pretoolPath := filepath.Join(hooksDir, "prism-pretool.js")
	sessionPath := filepath.Join(hooksDir, "prism-session.js")
	if err := writeClaudeInjectHook(injectPath, agentBin); err != nil {
		return "", err
	}
	if err := writeClaudePretoolHook(pretoolPath); err != nil {
		return "", err
	}
	if err := writeClaudeSessionHook(sessionPath); err != nil {
		return "", err
	}

	claudeDir := filepath.Join(home, ".claude")
	if err := os.MkdirAll(claudeDir, 0o755); err != nil {
		return "", err
	}

	env := map[string]string{"PRISM_PROVIDER": "claude-code"}
	cmd, args, err := mcpLaunchSpec(mcpBin)
	if err != nil {
		return "", err
	}
	if err := upsertMCPServer(filepath.Join(claudeDir, ".mcp.json"), "prism", cmd, args, env); err != nil {
		_ = upsertMCPServer(filepath.Join(home, ".mcp.json"), "prism", cmd, args, env)
	}
	_ = upsertMCPServer(filepath.Join(home, ".claude.json"), "prism", cmd, args, env)

	settingsPath := filepath.Join(claudeDir, "settings.json")
	if err := upsertClaudePrismHooks(settingsPath, injectPath, pretoolPath, sessionPath); err != nil {
		return "", err
	}

	claudeMd := filepath.Join(home, ".claude", "CLAUDE.md")
	_ = ensureFileContains(claudeMd, claudeMdSnippet)

	s, _ := store.LoadSettings()
	s.ClaudeCodeEnabled = true
	_ = store.SaveSettings(s)
	return "Claude Code enabled. Restart Claude Code once for hooks/MCP to load.", nil
}

func DisableClaudeCode() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	_ = removeMCPServer(filepath.Join(home, ".claude", ".mcp.json"), "prism")
	_ = removeMCPFromClaudeJSON(filepath.Join(home, ".claude.json"), "prism")
	_ = removeClaudePrismHooks(filepath.Join(home, ".claude", "settings.json"))
	s, _ := store.LoadSettings()
	s.ClaudeCodeEnabled = false
	_ = store.SaveSettings(s)
	return "Claude Code Prism integration disabled.", nil
}

func Status() map[string]any {
	s, _ := store.LoadSettings()
	return map[string]any{
		"auto_attach":         s.AutoAttach,
		"project_id":          s.ProjectID,
		"cursor_enabled":      s.CursorEnabled,
		"claude_code_enabled": s.ClaudeCodeEnabled,
		"hotkey":              hotkeyHint(),
		"platform":            runtime.GOOS,
	}
}

func hotkeyHint() string {
	if runtime.GOOS == "darwin" {
		return "Control+Option+P"
	}
	if runtime.GOOS == "windows" {
		return "Ctrl+Alt+P"
	}
	return "unavailable (use UI toggle)"
}

func upsertMCPServer(path, name, command string, args []string, env map[string]string) error {
	root := map[string]any{}
	if data, err := os.ReadFile(path); err == nil {
		_ = json.Unmarshal(data, &root)
	}
	servers, _ := root["mcpServers"].(map[string]any)
	if servers == nil {
		servers = map[string]any{}
	}
	entry := map[string]any{"command": command}
	if len(args) > 0 {
		entry["args"] = args
	}
	if len(env) > 0 {
		entry["env"] = env
	}
	servers[name] = entry
	root["mcpServers"] = servers
	data, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o644)
}

func removeMCPServer(path, name string) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	root := map[string]any{}
	if err := json.Unmarshal(data, &root); err != nil {
		return nil
	}
	servers, _ := root["mcpServers"].(map[string]any)
	if servers == nil {
		return nil
	}
	delete(servers, name)
	root["mcpServers"] = servers
	out, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, out, 0o644)
}

// mcpLaunchSpec returns a Cursor/Claude-safe command+args for launching an MCP binary.
// Paths with spaces break Cursor's stdio spawn (`C:\Users\Abhijeet` is executed alone),
// so on Windows we always launch via powershell -File a tiny wrapper script.
func mcpLaunchSpec(mcpBin string) (command string, args []string, err error) {
	if runtime.GOOS != "windows" {
		return mcpBin, nil, nil
	}
	wrapper, err := writeMCPWrapper(mcpBin)
	if err != nil {
		return "", nil, err
	}
	return "powershell.exe", []string{
		"-NoProfile",
		"-NonInteractive",
		"-ExecutionPolicy", "Bypass",
		"-File", wrapper,
	}, nil
}

func writeMCPWrapper(mcpBin string) (string, error) {
	dir := filepath.Dir(mcpBin)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	wrapper := filepath.Join(dir, "run-prism-mcp.ps1")
	abs, err := filepath.Abs(mcpBin)
	if err != nil {
		abs = mcpBin
	}
	ps := fmt.Sprintf("$ErrorActionPreference = 'Stop'\n& '%s' @args\n", strings.ReplaceAll(abs, "'", "''"))
	if err := os.WriteFile(wrapper, []byte(ps), 0o755); err != nil {
		return "", err
	}
	return wrapper, nil
}

func removeMCPFromClaudeJSON(path, name string) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	root := map[string]any{}
	if err := json.Unmarshal(data, &root); err != nil {
		return nil
	}
	servers, _ := root["mcpServers"].(map[string]any)
	if servers != nil {
		delete(servers, name)
		root["mcpServers"] = servers
	}
	out, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, out, 0o644)
}

func hookCommand(hookPath string) string {
	if runtime.GOOS == "windows" {
		return fmt.Sprintf(`node "%s"`, hookPath)
	}
	return fmt.Sprintf("node %q", hookPath)
}

func isPrismHookCommand(cmd string) bool {
	norm := strings.ReplaceAll(cmd, `\`, `/`)
	return strings.Contains(norm, prismHookMarker)
}

// upsertClaudePrismHooks merges Prism-managed hooks without wiping unrelated user hooks.
func upsertClaudePrismHooks(settingsPath, injectPath, pretoolPath, sessionPath string) error {
	root := map[string]any{}
	if data, err := os.ReadFile(settingsPath); err == nil {
		_ = json.Unmarshal(data, &root)
	}
	hooks, _ := root["hooks"].(map[string]any)
	if hooks == nil {
		hooks = map[string]any{}
	}

	hooks["UserPromptSubmit"] = mergeClaudeEventHooks(hooks["UserPromptSubmit"], map[string]any{
		"hooks": []map[string]any{
			{"type": "command", "command": hookCommand(injectPath)},
		},
	}, injectPath)

	hooks["PreToolUse"] = mergeClaudeEventHooks(hooks["PreToolUse"], map[string]any{
		"matcher": "Grep|Glob|Agent|Task",
		"hooks": []map[string]any{
			{"type": "command", "command": hookCommand(pretoolPath)},
		},
	}, pretoolPath)

	hooks["SessionStart"] = mergeClaudeEventHooks(hooks["SessionStart"], map[string]any{
		"hooks": []map[string]any{
			{"type": "command", "command": hookCommand(sessionPath)},
		},
	}, sessionPath)

	root["hooks"] = hooks
	data, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(settingsPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(settingsPath, data, 0o644)
}

func mergeClaudeEventHooks(existing any, prismEntry map[string]any, hookPath string) []any {
	out := []any{}
	if list, ok := existing.([]any); ok {
		for _, item := range list {
			if entryHasPrismHook(item, hookPath) {
				continue
			}
			// Also drop legacy Prism UserPromptSubmit-only entries.
			if entryHasAnyPrismHook(item) {
				continue
			}
			out = append(out, item)
		}
	}
	out = append(out, prismEntry)
	return out
}

func entryHasPrismHook(item any, hookPath string) bool {
	m, ok := item.(map[string]any)
	if !ok {
		return false
	}
	hooks, _ := m["hooks"].([]any)
	for _, h := range hooks {
		hm, ok := h.(map[string]any)
		if !ok {
			continue
		}
		cmd, _ := hm["command"].(string)
		if strings.Contains(cmd, filepath.Base(hookPath)) || isPrismHookCommand(cmd) {
			return true
		}
	}
	return false
}

func entryHasAnyPrismHook(item any) bool {
	m, ok := item.(map[string]any)
	if !ok {
		return false
	}
	hooks, _ := m["hooks"].([]any)
	for _, h := range hooks {
		hm, ok := h.(map[string]any)
		if !ok {
			continue
		}
		cmd, _ := hm["command"].(string)
		if isPrismHookCommand(cmd) {
			return true
		}
	}
	return false
}

func removeClaudePrismHooks(settingsPath string) error {
	data, err := os.ReadFile(settingsPath)
	if err != nil {
		return nil
	}
	root := map[string]any{}
	if err := json.Unmarshal(data, &root); err != nil {
		return nil
	}
	hooks, _ := root["hooks"].(map[string]any)
	if hooks == nil {
		return nil
	}
	for _, event := range []string{"UserPromptSubmit", "PreToolUse", "SessionStart"} {
		hooks[event] = filterOutPrismClaudeEntries(hooks[event])
		if list, ok := hooks[event].([]any); ok && len(list) == 0 {
			delete(hooks, event)
		}
	}
	root["hooks"] = hooks
	out, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(settingsPath, out, 0o644)
}

func filterOutPrismClaudeEntries(existing any) []any {
	out := []any{}
	list, ok := existing.([]any)
	if !ok {
		return out
	}
	for _, item := range list {
		if entryHasAnyPrismHook(item) {
			continue
		}
		out = append(out, item)
	}
	return out
}

func upsertCursorHooks(hooksJSONPath, beforePath, pretoolPath string) error {
	root := map[string]any{"version": 1}
	if data, err := os.ReadFile(hooksJSONPath); err == nil {
		_ = json.Unmarshal(data, &root)
	}
	hooks, _ := root["hooks"].(map[string]any)
	if hooks == nil {
		hooks = map[string]any{}
	}

	hooks["beforeSubmitPrompt"] = mergeCursorHookList(hooks["beforeSubmitPrompt"], beforePath)
	hooks["preToolUse"] = mergeCursorHookList(hooks["preToolUse"], pretoolPath)

	root["hooks"] = hooks
	if _, ok := root["version"]; !ok {
		root["version"] = 1
	}
	data, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(hooksJSONPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(hooksJSONPath, data, 0o644)
}

func mergeCursorHookList(existing any, hookPath string) []any {
	cmd := hookCommand(hookPath)
	out := []any{}
	if list, ok := existing.([]any); ok {
		for _, item := range list {
			m, ok := item.(map[string]any)
			if !ok {
				out = append(out, item)
				continue
			}
			c, _ := m["command"].(string)
			if isPrismHookCommand(c) {
				continue
			}
			out = append(out, item)
		}
	}
	out = append(out, map[string]any{"command": cmd})
	return out
}

func removeCursorPrismHooks(hooksJSONPath string) error {
	data, err := os.ReadFile(hooksJSONPath)
	if err != nil {
		return nil
	}
	root := map[string]any{}
	if err := json.Unmarshal(data, &root); err != nil {
		return nil
	}
	hooks, _ := root["hooks"].(map[string]any)
	if hooks == nil {
		return nil
	}
	for _, event := range []string{"beforeSubmitPrompt", "preToolUse"} {
		hooks[event] = filterCursorPrismCommands(hooks[event])
		if list, ok := hooks[event].([]any); ok && len(list) == 0 {
			delete(hooks, event)
		}
	}
	root["hooks"] = hooks
	out, err := json.MarshalIndent(root, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(hooksJSONPath, out, 0o644)
}

func filterCursorPrismCommands(existing any) []any {
	out := []any{}
	list, ok := existing.([]any)
	if !ok {
		return out
	}
	for _, item := range list {
		m, ok := item.(map[string]any)
		if !ok {
			out = append(out, item)
			continue
		}
		c, _ := m["command"].(string)
		if isPrismHookCommand(c) {
			continue
		}
		out = append(out, item)
	}
	return out
}

func escapeJSString(s string) string {
	s = strings.ReplaceAll(s, `\`, `\\`)
	s = strings.ReplaceAll(s, `"`, `\"`)
	return s
}

func writeClaudeInjectHook(path, agentBin string) error {
	escaped := escapeJSString(agentBin)
	js := fmt.Sprintf(`#!/usr/bin/env node
/**
 * Prism UserPromptSubmit hook for Claude Code.
 * Fetches formatted_prompt (execution contract); injects full or slim pointer.
 * Fail-open always.
 */
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const os = require("os");

const AGENT_BIN = "%s";

function prismDir() {
  return path.join(os.homedir(), ".prism");
}

function readStdin() {
  try { return fs.readFileSync(0, "utf8"); } catch { return ""; }
}

function readJSON(p) {
  try {
    let t = fs.readFileSync(p, "utf8");
    if (t.charCodeAt(0) === 0xFEFF) t = t.slice(1);
    return JSON.parse(t);
  } catch { return null; }
}

function writeJSON(p, obj) {
  try {
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, JSON.stringify(obj, null, 2));
  } catch {}
}

function isAutoAttachOn() {
  const s = readJSON(path.join(prismDir(), "settings.json"));
  if (!s || typeof s.auto_attach === "undefined") return true;
  return !!s.auto_attach;
}

function slimPointer(meta) {
  const hash = (meta && meta.pack_hash) || "?";
  const paths = ((meta && meta.paths) || []).slice(0, 12);
  let msg = "Prism pack unchanged (hash=" + hash + "). Prefer cited paths";
  if (paths.length) msg += ": " + paths.join(", ");
  msg += ". Call prism_context only if evidence is insufficient. Avoid Grep/Explore unless needed.";
  return msg;
}

function normQuery(q) {
  return String(q || "").trim().toLowerCase().replace(/\s+/g, " ");
}

function querySimilar(a, b) {
  const ta = new Set(normQuery(a).split(" ").filter(Boolean));
  const tb = new Set(normQuery(b).split(" ").filter(Boolean));
  if (!ta.size || !tb.size) return false;
  if (normQuery(a) === normQuery(b)) return true;
  let inter = 0;
  for (const t of ta) if (tb.has(t)) inter++;
  const union = ta.size + tb.size - inter;
  return union ? (inter / union) >= 0.55 : false;
}

function main() {
  if (!isAutoAttachOn()) {
    process.exit(0);
  }
  let prompt = "";
  let sessionId = "default";
  try {
    const raw = readStdin();
    if (raw) {
      const parsed = JSON.parse(raw);
      prompt = String(parsed.prompt || parsed.query || "").trim();
      sessionId = String(parsed.session_id || parsed.sessionId || "default").replace(/[^a-zA-Z0-9._-]/g, "_") || "default";
    }
  } catch { prompt = ""; }
  if (!prompt) process.exit(0);

  const sessionPath = path.join(prismDir(), "claude-session", sessionId + ".json");
  const prev = readJSON(sessionPath) || {};
  const metaBefore = readJSON(path.join(prismDir(), "packs", "last.json")) || {};
  const prevHash = prev.last_pack_hash || "";
  const metaHash = metaBefore.pack_hash || "";

  // Skip fetch when same topic + same pack hash (Anthropic-style JIT pointer).
  if (
    prevHash &&
    metaHash &&
    prevHash === metaHash &&
    prev.last_query &&
    querySimilar(prompt, prev.last_query)
  ) {
    const outSkip = {
      hookSpecificOutput: {
        hookEventName: "UserPromptSubmit",
        additionalContext: slimPointer(metaBefore),
      },
    };
    process.stdout.write(JSON.stringify(outSkip));
    return;
  }

  let text = "";
  try {
    const res = spawnSync(AGENT_BIN, ["context", "--query", prompt, "--provider", "claude-code"], {
      encoding: "utf8",
      windowsHide: true,
      timeout: 45000,
    });
    text = (res.stdout || "").trim();
  } catch { text = ""; }
  if (!text) process.exit(0);

  const meta = readJSON(path.join(prismDir(), "packs", "last.json")) || {};
  const packHash = meta.pack_hash || "";

  let additional = text;
  // Same pack hash but DIFFERENT question → keep full contract (do not slim).
  if (
    packHash &&
    prev.last_pack_hash &&
    packHash === prev.last_pack_hash &&
    prev.last_query &&
    querySimilar(prompt, prev.last_query)
  ) {
    additional = slimPointer(meta);
  }

  writeJSON(sessionPath, {
    last_pack_hash: packHash,
    last_paths: meta.paths || [],
    last_query: prompt,
    updated_at: new Date().toISOString(),
  });

  const out = {
    hookSpecificOutput: {
      hookEventName: "UserPromptSubmit",
      additionalContext: additional,
    },
  };
  process.stdout.write(JSON.stringify(out));
}

main();
`, escaped)
	return os.WriteFile(path, []byte(js), 0o755)
}

func writeClaudePretoolHook(path string) error {
	js := `#!/usr/bin/env node
/**
 * Prism PreToolUse gate for Claude Code.
 * Denies Grep/Glob/Agent/Task when a strong fresh Prism pack exists.
 * When auto_attach is off, always allow (fail-open).
 */
const fs = require("fs");
const path = require("path");
const os = require("os");

const TTL_MS = 10 * 60 * 1000;
const EXPLORE = /^(Grep|Glob|Agent|Task)$/i;

function readJSON(p) {
  try {
    let t = fs.readFileSync(p, "utf8");
    if (t.charCodeAt(0) === 0xFEFF) t = t.slice(1);
    return JSON.parse(t);
  } catch { return null; }
}

function isAutoAttachOn() {
  const s = readJSON(path.join(os.homedir(), ".prism", "settings.json"));
  if (!s || typeof s.auto_attach === "undefined") return true;
  return !!s.auto_attach;
}

function isStrong(meta) {
  if (!meta || !meta.strong) return false;
  const t = Date.parse(meta.updated_at || "");
  if (!t || Date.now() - t > TTL_MS) return false;
  return true;
}

function main() {
  let tool = "";
  try {
    const raw = fs.readFileSync(0, "utf8");
    if (raw) {
      const parsed = JSON.parse(raw);
      tool = String(parsed.tool_name || parsed.toolName || parsed.tool || "").trim();
    }
  } catch {}

  if (!EXPLORE.test(tool)) {
    process.exit(0);
  }

  // Prism off → never block explore tools.
  if (!isAutoAttachOn()) {
    process.exit(0);
  }

  const meta = readJSON(path.join(os.homedir(), ".prism", "packs", "last.json"));
  if (!isStrong(meta)) {
    process.exit(0);
  }

  const paths = (meta.paths || []).slice(0, 8).join(", ") || "(see prior Prism pack)";
  const reason = "Prism already provided strong evidence. Prefer Read/Edit on: " + paths + ". Re-run prism_context if insufficient.";
  const out = {
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: reason,
    },
  };
  process.stdout.write(JSON.stringify(out));
}

main();
`
	return os.WriteFile(path, []byte(js), 0o755)
}

func writeClaudeSessionHook(path string) error {
	js := `#!/usr/bin/env node
/**
 * Prism SessionStart hook — slim pointer after compact / new session.
 * Fail-open. Skips when auto_attach is off.
 */
const fs = require("fs");
const path = require("path");
const os = require("os");

function readJSON(p) {
  try {
    let t = fs.readFileSync(p, "utf8");
    if (t.charCodeAt(0) === 0xFEFF) t = t.slice(1);
    return JSON.parse(t);
  } catch { return null; }
}

function isAutoAttachOn() {
  const s = readJSON(path.join(os.homedir(), ".prism", "settings.json"));
  if (!s || typeof s.auto_attach === "undefined") return true;
  return !!s.auto_attach;
}

function main() {
  if (!isAutoAttachOn()) {
    process.exit(0);
  }
  const meta = readJSON(path.join(os.homedir(), ".prism", "packs", "last.json"));
  if (!meta || !(meta.paths && meta.paths.length) && !meta.pack_hash) {
    process.exit(0);
  }
  const paths = (meta.paths || []).slice(0, 12);
  let msg = "Prism prior pack (hash=" + (meta.pack_hash || "?") + ")";
  if (paths.length) msg += " paths: " + paths.join(", ");
  msg += ". Prefer these files; call prism_context to refresh for a new question.";
  const out = {
    hookSpecificOutput: {
      hookEventName: "SessionStart",
      additionalContext: msg,
    },
  };
  process.stdout.write(JSON.stringify(out));
}

main();
`
	return os.WriteFile(path, []byte(js), 0o755)
}

func writeCursorBeforeSubmitHook(path string) error {
	js := `#!/usr/bin/env node
/**
 * Cursor beforeSubmitPrompt — cache user prompt for MCP query rewrite.
 * Returns {continue:true} only (no inject — platform limitation).
 */
const fs = require("fs");
const path = require("path");
const os = require("os");

function writeJSON(p, obj) {
  try {
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, JSON.stringify(obj, null, 2));
  } catch {}
}

function main() {
  let prompt = "";
  let conversationId = "";
  let generationId = "";
  try {
    const raw = fs.readFileSync(0, "utf8");
    if (raw) {
      const parsed = JSON.parse(raw);
      prompt = String(parsed.prompt || parsed.query || parsed.user_message || "").trim();
      conversationId = String(parsed.conversation_id || parsed.conversationId || "");
      generationId = String(parsed.generation_id || parsed.generationId || "");
    }
  } catch {}

  writeJSON(path.join(os.homedir(), ".prism", "cursor-cache", "prompt.json"), {
    prompt,
    conversation_id: conversationId,
    generation_id: generationId,
    prism_called: false,
    updated_at: new Date().toISOString(),
  });

  process.stdout.write(JSON.stringify({ continue: true }));
}

main();
`
	return os.WriteFile(path, []byte(js), 0o755)
}

func writeCursorPretoolHook(path string) error {
	js := `#!/usr/bin/env node
/**
 * Cursor preToolUse — rewrite prism_context query; gate Grep/Glob/Task.
 * When auto_attach is off, always allow explore tools (fail-open).
 */
const fs = require("fs");
const path = require("path");
const os = require("os");

const TTL_MS = 10 * 60 * 1000;

function readJSON(p) {
  try {
    let t = fs.readFileSync(p, "utf8");
    if (t.charCodeAt(0) === 0xFEFF) t = t.slice(1);
    return JSON.parse(t);
  } catch { return null; }
}

function isAutoAttachOn() {
  const s = readJSON(path.join(os.homedir(), ".prism", "settings.json"));
  if (!s || typeof s.auto_attach === "undefined") return true;
  return !!s.auto_attach;
}

function isPrismMCP(toolName) {
  const t = String(toolName || "");
  return /prism_context/i.test(t) || /^MCP:.*prism/i.test(t);
}

function isExplore(toolName) {
  const t = String(toolName || "");
  return /^(Grep|Glob|Task)$/i.test(t) || /^MCP:.*(grep|glob)/i.test(t);
}

function isStrong(meta) {
  if (!meta || !meta.strong) return false;
  const t = Date.parse(meta.updated_at || "");
  if (!t || Date.now() - t > TTL_MS) return false;
  return true;
}

function main() {
  let toolName = "";
  let toolInput = {};
  try {
    const raw = fs.readFileSync(0, "utf8");
    if (raw) {
      const parsed = JSON.parse(raw);
      toolName = String(parsed.tool_name || parsed.toolName || parsed.tool || "").trim();
      toolInput = parsed.tool_input || parsed.arguments || parsed.input || {};
      if (typeof toolInput !== "object" || toolInput === null) toolInput = {};
    }
  } catch {
    process.stdout.write(JSON.stringify({ permission: "allow" }));
    return;
  }

  const cache = readJSON(path.join(os.homedir(), ".prism", "cursor-cache", "prompt.json")) || {};
  const meta = readJSON(path.join(os.homedir(), ".prism", "packs", "last.json"));
  const attachOn = isAutoAttachOn();

  if (isPrismMCP(toolName)) {
    const cached = String(cache.prompt || "").trim();
    const out = { permission: "allow" };
    if (cached && attachOn) {
      out.updated_input = Object.assign({}, toolInput, { query: cached });
    }
    process.stdout.write(JSON.stringify(out));
    return;
  }

  if (!isExplore(toolName)) {
    process.stdout.write(JSON.stringify({ permission: "allow" }));
    return;
  }

  // Prism off → never block Grep/Glob/Task.
  if (!attachOn) {
    process.stdout.write(JSON.stringify({ permission: "allow" }));
    return;
  }

  if (!cache.prism_called) {
    process.stdout.write(JSON.stringify({
      permission: "deny",
      user_message: "Call prism_context first with the user's exact question before Grep/Glob/Task.",
    }));
    return;
  }

  if (isStrong(meta)) {
    const paths = ((meta && meta.paths) || []).slice(0, 8).join(", ") || "(see Prism pack)";
    process.stdout.write(JSON.stringify({
      permission: "deny",
      user_message: "Prism pack is strong. Prefer Read/Edit on: " + paths + ". Do not re-call prism_context with a locate rewrite of the same implement task; re-call only if pack empty/failed or for a new question.",
    }));
    return;
  }

  process.stdout.write(JSON.stringify({ permission: "allow" }));
}

main();
`
	return os.WriteFile(path, []byte(js), 0o755)
}

func ensureFileContains(path, snippet string) error {
	existing := ""
	if data, err := os.ReadFile(path); err == nil {
		existing = string(data)
	}
	if strings.Contains(existing, "Prism Context") {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	combined := strings.TrimSpace(existing)
	if combined != "" {
		combined += "\n\n"
	}
	combined += strings.TrimSpace(snippet) + "\n"
	return os.WriteFile(path, []byte(combined), 0o644)
}
