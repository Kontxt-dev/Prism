package agent

import (
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/prism-app/prism-agent/internal/scanner"
	"github.com/prism-app/prism-agent/internal/wsclient"
)

// wsLoop keeps a live RPC socket open to the backend so it can ask this
// agent to read/list files on demand (see the read_file/list_files tools in
// chat_service.py). It reconnects with exponential backoff and exits when
// StopDaemon closes r.stopCh, mirroring daemonLoop's shutdown handling.
func (r *Runtime) wsLoop() {
	backoff := time.Second
	const maxBackoff = 30 * time.Second

	handlers := map[string]wsclient.Handler{
		"list_files": r.handleLiveListFiles,
		"read_file":  r.handleLiveReadFile,
	}

	for {
		select {
		case <-r.stopCh:
			return
		default:
		}

		r.mu.RLock()
		token := r.cfg.DeviceToken
		apiURL := r.cfg.APIURL
		r.mu.RUnlock()

		if token == "" {
			if !r.sleepOrStop(backoff) {
				return
			}
			continue
		}

		conn, err := wsclient.Connect(apiURL, token)
		if err != nil {
			if !r.sleepOrStop(backoff) {
				return
			}
			if backoff < maxBackoff {
				backoff *= 2
				if backoff > maxBackoff {
					backoff = maxBackoff
				}
			}
			continue
		}
		backoff = time.Second

		_ = wsclient.Serve(conn, handlers, r.stopCh)
		_ = conn.Close()
	}
}

func (r *Runtime) sleepOrStop(d time.Duration) bool {
	select {
	case <-r.stopCh:
		return false
	case <-time.After(d):
		return true
	}
}

type liveFileParams struct {
	ProjectID string `json:"project_id"`
	Path      string `json:"path"`
	Pattern   string `json:"pattern"`
}

func (r *Runtime) resolveProjectRoot(projectID string) (string, error) {
	if r.indexDB == nil {
		return "", fmt.Errorf("index db unavailable")
	}
	projects, err := r.indexDB.ListSyncedProjects()
	if err != nil {
		return "", err
	}
	for _, p := range projects {
		if p.ProjectID == projectID {
			return p.RootPath, nil
		}
	}
	return "", fmt.Errorf("project %q is not synced by this agent", projectID)
}

// handleLiveListFiles returns every path this agent would index for the
// project; the backend's build_listing() (the same function the index-based
// list_files tool already uses) does the path/pattern filtering, so no
// filtering happens here.
func (r *Runtime) handleLiveListFiles(raw json.RawMessage) (any, error) {
	var params liveFileParams
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	result, err := scanner.Scan(root)
	if err != nil {
		return nil, err
	}
	paths := make([]string, 0, len(result.Files))
	for _, f := range result.Files {
		paths = append(paths, f.Path)
	}
	return map[string]any{"paths": paths}, nil
}

const maxLiveReadBytes = 4 * 1024 * 1024

// handleLiveReadFile always returns the whole file; the agent has no parser
// to resolve a `symbol`, and the backend's build_file_read() already knows
// how to window a whole-file chunk down to a start/end range.
func (r *Runtime) handleLiveReadFile(raw json.RawMessage) (any, error) {
	var params liveFileParams
	if err := json.Unmarshal(raw, &params); err != nil {
		return nil, err
	}
	root, err := r.resolveProjectRoot(params.ProjectID)
	if err != nil {
		return nil, err
	}
	// IsAllowedPath is the authoritative security boundary: it rejects
	// traversal/absolute paths and anything indexing itself would exclude
	// (ignored dirs, .gitignore/.prismignore patterns, secret filenames).
	abs, err := scanner.IsAllowedPath(root, params.Path)
	if err != nil {
		return nil, err
	}
	info, err := os.Stat(abs)
	if err != nil {
		return nil, err
	}
	if info.IsDir() {
		return nil, fmt.Errorf("%q is a directory", params.Path)
	}
	if info.Size() > maxLiveReadBytes {
		return nil, fmt.Errorf("file too large to read live (%d bytes)", info.Size())
	}
	content, err := os.ReadFile(abs)
	if err != nil {
		return nil, err
	}
	text := string(content)
	totalLines := 0
	if text != "" {
		totalLines = strings.Count(text, "\n") + 1
	}
	return map[string]any{"content": text, "total_lines": totalLines}, nil
}
