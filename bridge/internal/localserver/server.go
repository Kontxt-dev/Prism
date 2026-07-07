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

	"github.com/prism-app/prism-bridge/internal/pair"
)

const DefaultPort = 3737

// Server handles local pairing requests from the browser.
type Server struct {
	port           int
	allowedOrigins []string
	onPaired       func()
}

// New creates a local pair server.
func New(port int, allowedOrigins []string, onPaired func()) *Server {
	if port == 0 {
		port = DefaultPort
	}
	return &Server{port: port, allowedOrigins: allowedOrigins, onPaired: onPaired}
}

// ListenAndServe blocks until ctx is cancelled.
func (s *Server) ListenAndServe(ctx context.Context) error {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", s.handleHealth)
	mux.HandleFunc("/pair", s.handlePair)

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
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": "prism-bridge"})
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
