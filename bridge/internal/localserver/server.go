// Package localserver exposes a localhost HTTP API so the Prism web UI can
// trigger pairing without terminal commands (http://127.0.0.1:3737/pair).
package localserver

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/logging"
	"github.com/prism-app/prism-bridge/internal/mcp"
	"github.com/prism-app/prism-bridge/internal/pair"
	"github.com/prism-app/prism-bridge/internal/pending"
	"github.com/prism-app/prism-bridge/internal/workspace"
)

const DefaultPort = 3737

// Server handles local pairing requests from the browser.
type Server struct {
	port           int
	allowedOrigins []string
	onPaired       func()
	onNotify       NotifyHandler
}

// New creates a local pair server.
func New(port int, allowedOrigins []string, onPaired func()) *Server {
	if port == 0 {
		port = DefaultPort
	}
	return &Server{port: port, allowedOrigins: allowedOrigins, onPaired: onPaired}
}

// WithNotifyHandler registers a handler called when Cursor hooks POST /v1/notify.
func (s *Server) WithNotifyHandler(h NotifyHandler) *Server {
	s.onNotify = h
	return s
}

// ListenAndServe blocks until ctx is cancelled.
func (s *Server) ListenAndServe(ctx context.Context) error {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", s.handleHealth)
	mux.HandleFunc("/pair", s.handlePair)
	mux.HandleFunc("/v1/notify", s.handleNotify)
	mux.HandleFunc("/v1/workspaces/recent", s.handleWorkspacesRecent)
	mux.HandleFunc("/v1/workspaces/pick/", s.handleWorkspacesPick)
	mux.HandleFunc("/v1/workspaces/pick", s.handleWorkspacesPick)
	mux.HandleFunc("/v1/workspaces/sync", s.handleWorkspacesSync)

	addr := fmt.Sprintf("127.0.0.1:%d", s.port)
	srv := &http.Server{
		Addr:              addr,
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}

	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return fmt.Errorf("listen %s: %w", addr, err)
	}

	go func() {
		<-ctx.Done()
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdownCtx)
	}()

	log.Printf("prism-bridge: local server listening on http://%s", addr)
	err = srv.Serve(ln)
	if err != nil && err != http.ErrServerClosed {
		return err
	}
	return nil
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	s.setCORS(w, r)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	paired := false
	mcpURL := ""
	if cfg, err := config.Load(); err == nil && cfg != nil {
		paired = cfg.IsLoggedIn()
		if paired {
			mcpURL = fmt.Sprintf("%s/mcp", cfg.APIBase())
		}
	}
	hooksOK := hooks.IsInstalled()
	mcpPath, mcpOK := mcp.PrimaryConfigStatus()
	logging.SetPaired(paired)
	logging.SetHooksInstalled(hooksOK)
	logging.SetMCPConfigured(mcpOK, mcpPath, mcpURL)

	snap := logging.Snapshot()
	writeJSON(w, http.StatusOK, map[string]interface{}{
		"status":            "ok",
		"service":           "prism-bridge",
		"paired":            paired,
		"pending_events":    pending.Count(),
		"hooks_installed":   hooksOK,
		"mcp_configured":    mcpOK,
		"mcp_path":          mcpPath,
		"mcp_url":           mcpURL,
		"active_workspace":  snap.ActiveWorkspace,
		"last_hook_at":      formatTimePtr(snap.LastHookAt),
		"last_hook_name":    snap.LastHookName,
		"last_hook_event":   snap.LastHookEvent,
		"last_hook_file":    snap.LastHookFile,
		"last_hook_source":  snap.LastHookSource,
		"hook_count":        snap.HookCount,
		"last_event_sent_at": formatTimePtr(snap.LastEventSentAt),
		"last_event_type":   snap.LastEventType,
		"last_event_error":  snap.LastEventError,
		"last_heartbeat_at": formatTimePtr(snap.LastHeartbeatAt),
		"daemon_started_at": snap.DaemonStartedAt.Format(time.RFC3339),
		"bridge_version":    snap.BridgeVersion,
		"log_path":          snap.LogPath,
		"hook_log_path":     snap.HookLogPath,
		"cursor_live":       snap.LastHookSource == "cursor_live" && snap.LastHookAt != nil &&
			time.Since(*snap.LastHookAt) < 10*time.Minute,
	})
}

func formatTimePtr(t *time.Time) string {
	if t == nil {
		return ""
	}
	return t.UTC().Format(time.RFC3339)
}

func (s *Server) handlePair(w http.ResponseWriter, r *http.Request) {
	s.setCORS(w, r)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodGet && r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method not allowed"})
		return
	}

	code := r.URL.Query().Get("code")
	apiURL := r.URL.Query().Get("api")
	if code == "" || apiURL == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "code and api query params required"})
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
	defer cancel()

	result, err := pair.Complete(ctx, code, apiURL)
	if err != nil {
		log.Printf("pair failed: %v", err)
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	if s.onPaired != nil {
		s.onPaired()
	}

	writeJSON(w, http.StatusOK, map[string]interface{}{
		"status":      "connected",
		"device_name": result.DeviceName,
		"mcp_path":    result.MCPPath,
	})
}

// handleNotify is called by Cursor hooks and bridge-initiated sync.
// Body: {"workspace": "...", "event": "...", "path": "...", "hook": "workspaceOpen", "source": "cursor_live"}
func (s *Server) handleNotify(w http.ResponseWriter, r *http.Request) {
	// Allow local-only; no CORS needed (called by shell script, not browser)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "POST only"})
		return
	}

	var body struct {
		Workspace string `json:"workspace"`
		Event     string `json:"event"`
		Path      string `json:"path"`
		Hook      string `json:"hook"`
		Source    string `json:"source"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid JSON"})
		return
	}

	if body.Event == "" {
		body.Event = "workspace_opened"
	}
	body.Workspace = workspace.NormalizePath(body.Workspace)

	source := body.Source
	if source == "" {
		if body.Hook != "" {
			source = "cursor_live"
		} else {
			source = "bridge_internal"
		}
	}

	log.Printf(
		"notify: source=%s hook=%s event=%s workspace=%s path=%s",
		source, body.Hook, body.Event, body.Workspace, body.Path,
	)
	logging.RecordHookCall(source, body.Hook, body.Event, body.Workspace, body.Path)
	logging.AppendHookLog(fmt.Sprintf(
		"source=%s hook=%s event=%s workspace=%s path=%s",
		source, body.Hook, body.Event, body.Workspace, body.Path,
	))

	if s.onNotify != nil && body.Workspace != "" {
		s.onNotify(NotifyEvent{
			Workspace: body.Workspace,
			Event:     body.Event,
			FilePath:  body.Path,
			Hook:      body.Hook,
			Source:    source,
		})
	} else if body.Workspace == "" {
		log.Printf("notify: dropped — empty workspace (hook=%s source=%s)", body.Hook, source)
	}

	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (s *Server) setCORS(w http.ResponseWriter, r *http.Request) {
	origin := r.Header.Get("Origin")
	allowed := origin == "" || origin == "null"
	for _, o := range s.allowedOrigins {
		if o == "*" || o == origin {
			allowed = true
			break
		}
	}
	if allowed && origin != "" {
		w.Header().Set("Access-Control-Allow-Origin", origin)
	} else if allowed {
		w.Header().Set("Access-Control-Allow-Origin", "*")
	}
	w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type")
	w.Header().Set("Access-Control-Max-Age", "86400")
}

func writeJSON(w http.ResponseWriter, status int, body interface{}) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

// IsRunning checks if the local bridge server responds on the given port.
func IsRunning(port int) bool {
	if port == 0 {
		port = DefaultPort
	}
	client := &http.Client{Timeout: 500 * time.Millisecond}
	resp, err := client.Get(fmt.Sprintf("http://127.0.0.1:%d/health", port))
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

// DefaultAllowedOrigins returns common dev/prod frontend origins for CORS.
func DefaultAllowedOrigins() []string {
	return []string{
		"http://localhost:3000",
		"http://127.0.0.1:3000",
		"http://localhost:3001",
		"http://127.0.0.1:3001",
		"http://localhost:3002",
		"http://127.0.0.1:3002",
		"http://192.168.1.101:3002",
		"*",
	}
}

// ParsePairURL handles prism-bridge://pair?code=...&api=...
func ParsePairURL(raw string) (code, apiURL string, ok bool) {
	raw = strings.TrimSpace(raw)
	if !strings.HasPrefix(raw, "prism-bridge://") {
		return "", "", false
	}
	u := strings.TrimPrefix(raw, "prism-bridge://")
	if strings.HasPrefix(u, "pair?") {
		u = strings.TrimPrefix(u, "pair?")
	} else if strings.HasPrefix(u, "pair/") {
		u = strings.TrimPrefix(u, "pair/")
	}
	for _, part := range strings.Split(u, "&") {
		kv := strings.SplitN(part, "=", 2)
		if len(kv) != 2 {
			continue
		}
		switch kv[0] {
		case "code":
			code = kv[1]
		case "api":
			apiURL = kv[1]
		}
	}
	return code, apiURL, code != "" && apiURL != ""
}
