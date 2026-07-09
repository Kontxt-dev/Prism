package localserver

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/cursorrecent"
	"github.com/prism-app/prism-bridge/internal/daemonnotify"
	"github.com/prism-app/prism-bridge/internal/picker"
	"github.com/prism-app/prism-bridge/internal/remotindex"
	"github.com/prism-app/prism-bridge/internal/workspace"
)

type pickJob struct {
	mu     sync.Mutex
	result picker.Result
}

var (
	pickJobs   sync.Map
	pickJobTTL = 10 * time.Minute
)

func (s *Server) handleWorkspacesRecent(w http.ResponseWriter, r *http.Request) {
	s.setCORS(w, r)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodGet {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "GET only"})
		return
	}

	query := strings.TrimSpace(r.URL.Query().Get("q"))
	entries, err := cursorrecent.List(query)
	if err != nil {
		writeJSON(w, http.StatusOK, map[string]interface{}{
			"workspaces": []cursorrecent.Entry{},
			"available":  false,
			"message":    "Cursor workspace history not found on this machine",
		})
		return
	}

	writeJSON(w, http.StatusOK, map[string]interface{}{
		"workspaces": entries,
		"available":  true,
	})
}

func (s *Server) handleWorkspacesPick(w http.ResponseWriter, r *http.Request) {
	s.setCORS(w, r)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}

	// GET /v1/workspaces/pick/{id} — poll job status
	if r.Method == http.MethodGet {
		id := strings.TrimPrefix(r.URL.Path, "/v1/workspaces/pick/")
		id = strings.Trim(id, "/")
		if id == "" || strings.Contains(id, "/") {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "job id required"})
			return
		}
		raw, ok := pickJobs.Load(id)
		if !ok {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "unknown pick job"})
			return
		}
		job := raw.(*pickJob)
		job.mu.Lock()
		result := job.result
		job.mu.Unlock()
		writeJSON(w, http.StatusOK, map[string]interface{}{
			"job_id": id,
			"status": result.Status,
			"path":   result.Path,
			"error":  result.Error,
		})
		return
	}

	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "POST or GET only"})
		return
	}

	jobID, err := newPickJobID()
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not start picker"})
		return
	}

	job := &pickJob{result: picker.Result{Status: "pending"}}
	pickJobs.Store(jobID, job)
	time.AfterFunc(pickJobTTL, func() { pickJobs.Delete(jobID) })

	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
		defer cancel()

		path, cancelled, pickErr := picker.PickFolder(ctx)
		job.mu.Lock()
		defer job.mu.Unlock()
		switch {
		case pickErr != nil:
			job.result = picker.Result{Status: "error", Error: pickErr.Error()}
		case cancelled:
			job.result = picker.Result{Status: "cancelled"}
		default:
			job.result = picker.Result{Status: "done", Path: normalizeHostPath(path)}
		}
	}()

	writeJSON(w, http.StatusAccepted, map[string]interface{}{
		"job_id":  jobID,
		"status":  "pending",
		"poll_url": "/v1/workspaces/pick/" + jobID,
	})
}

func (s *Server) handleWorkspacesSync(w http.ResponseWriter, r *http.Request) {
	s.setCORS(w, r)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "POST only"})
		return
	}

	var body struct {
		Path string `json:"path"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid JSON"})
		return
	}

	path := normalizeHostPath(body.Path)
	if path == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "path is required"})
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
	defer cancel()

	if err := syncWorkspacePath(ctx, path); err != nil {
		log.Printf("workspaces sync failed: %v", err)
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	writeJSON(w, http.StatusOK, map[string]interface{}{
		"status":  "ok",
		"path":    path,
		"message": "Workspace synced to Prism",
	})
}

func syncWorkspacePath(ctx context.Context, path string) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if !cfg.IsLoggedIn() {
		return fmt.Errorf("not connected — run Connect in the Prism web app first")
	}

	path = workspace.NormalizePath(path)

	// Route through the daemon notify handler when running (starts watcher + dedupes).
	if IsRunning(DefaultPort) {
		return daemonnotify.Post(DefaultPort, path, "workspace_opened", "ui_sync")
	}

	client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
	resp, err := client.SendEvent(ctx, api.BridgeEvent{
		EventType:   "workspace_opened",
		DeviceToken: cfg.DeviceToken,
		ProjectRoot: path,
		Payload: map[string]interface{}{
			"name":   filepath.Base(path),
			"source": "ui_sync",
		},
	})
	if err != nil {
		return fmt.Errorf("send workspace event: %w", err)
	}
	remotindex.MaybeStartFromEvent(client, resp, nil)
	return nil
}

func normalizeHostPath(path string) string {
	path = strings.TrimSpace(path)
	if path == "" {
		return ""
	}
	if strings.HasPrefix(path, "/") && len(path) >= 3 && path[2] == ':' {
		path = path[1:]
	}
	return filepath.Clean(path)
}

func newPickJobID() (string, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return hex.EncodeToString(b), nil
}
