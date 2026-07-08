// Package remotindex pushes local project scans to the Prism backend for cross-device indexing.
package remotindex

import (
	"context"
	"encoding/base64"
	"fmt"
	"log"
	"strings"
	"sync"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/codescan"
	"github.com/prism-app/prism-bridge/internal/logging"
)

const (
	maxFilesPerBatch = 150
	maxBatchBytes    = 2 * 1024 * 1024
)

var inFlight sync.Map

// ProjectIDStore persists the Prism project id for the active workspace.
type ProjectIDStore interface {
	ProjectID() string
	SetProjectID(string) error
}

// Request describes a remote index job from the API.
type Request struct {
	ProjectID string
	HostRoot  string
	Deep      bool
}

// Run scans hostRoot locally and uploads file batches to the backend.
func Run(ctx context.Context, client *api.Client, req Request) error {
	if client == nil {
		return fmt.Errorf("api client is nil")
	}
	if req.ProjectID == "" || req.HostRoot == "" {
		return fmt.Errorf("project_id and host_root are required")
	}

	log.Printf("remotindex: scanning %s", req.HostRoot)
	files, err := codescan.ScanDirectory(req.HostRoot)
	if err != nil {
		return fmt.Errorf("scan: %w", err)
	}
	log.Printf("remotindex: found %d files", len(files))

	if len(files) == 0 {
		_, err = client.PushIndexBatch(ctx, api.IndexPushRequest{
			ProjectID:    req.ProjectID,
			HostRoot:     req.HostRoot,
			Files:        []api.IndexFileEntry{},
			BatchIndex:   0,
			TotalBatches: 1,
			Done:         true,
			Deep:         req.Deep,
		})
		return err
	}

	batches := buildBatches(files)
	total := len(batches)

	for i, batch := range batches {
		entries := filesToEntries(batch)
		done := i == total-1
		pushCtx, cancel := context.WithTimeout(ctx, 2*time.Minute)
		_, err = client.PushIndexBatch(pushCtx, api.IndexPushRequest{
			ProjectID:    req.ProjectID,
			HostRoot:     req.HostRoot,
			Files:        entries,
			BatchIndex:   i,
			TotalBatches: total,
			Done:         done,
			Deep:         req.Deep,
		})
		cancel()
		if err != nil {
			return fmt.Errorf("push batch %d/%d: %w", i+1, total, err)
		}
		log.Printf("remotindex: pushed batch %d/%d (%d files)", i+1, total, len(batch))
	}

	return nil
}

// PushFileChanges uploads incremental updates for changed relative paths.
func PushFileChanges(ctx context.Context, client *api.Client, req Request, relPaths []string) error {
	if client == nil || req.ProjectID == "" || req.HostRoot == "" || len(relPaths) == 0 {
		return nil
	}

	var files []codescan.File
	for _, rel := range relPaths {
		rel = strings.TrimPrefix(strings.ReplaceAll(rel, "\\", "/"), "/")
		if rel == "" {
			continue
		}
		f, err := codescan.ReadRelativeFile(req.HostRoot, rel)
		if err != nil {
			continue
		}
		files = append(files, f)
	}
	if len(files) == 0 {
		return nil
	}

	batches := buildBatches(files)
	for i, batch := range batches {
		pushCtx, cancel := context.WithTimeout(ctx, 90*time.Second)
		_, err := client.PushIndexBatch(pushCtx, api.IndexPushRequest{
			ProjectID:  req.ProjectID,
			HostRoot:   req.HostRoot,
			Files:      filesToEntries(batch),
			BatchIndex: i,
			Done:       false,
			Deep:       false,
		})
		cancel()
		if err != nil {
			return err
		}
	}
	return nil
}

func buildBatches(files []codescan.File) [][]codescan.File {
	sizeBatches := codescan.SplitBySize(files, maxBatchBytes)
	var batches [][]codescan.File
	for _, b := range sizeBatches {
		batches = append(batches, codescan.Chunk(b, maxFilesPerBatch)...)
	}
	return batches
}

func filesToEntries(batch []codescan.File) []api.IndexFileEntry {
	entries := make([]api.IndexFileEntry, 0, len(batch))
	for _, f := range batch {
		entries = append(entries, api.IndexFileEntry{
			Path:          f.Path,
			Language:      f.Language,
			ContentHash:   f.ContentHash,
			ContentBase64: base64.StdEncoding.EncodeToString(f.Content),
		})
	}
	return entries
}

// RunAsync starts indexing in a background goroutine (skips if already running for project).
func RunAsync(client *api.Client, req Request) {
	if req.ProjectID == "" {
		return
	}
	if _, loaded := inFlight.LoadOrStore(req.ProjectID, true); loaded {
		return
	}
	go func() {
		defer inFlight.Delete(req.ProjectID)
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Minute)
		defer cancel()
		if err := Run(ctx, client, req); err != nil {
			logKey := "remotindex:" + req.ProjectID
			logging.RateLimitedf(logKey, 60*time.Second, "remotindex failed: %v", err)
			reportCtx, reportCancel := context.WithTimeout(context.Background(), 10*time.Second)
			_ = client.ReportIndexError(reportCtx, req.ProjectID, err.Error())
			reportCancel()
		}
	}()
}

// MaybeStartFromEvent checks an event response for a remote index request.
func MaybeStartFromEvent(client *api.Client, resp *api.BridgeEventResponse, store ProjectIDStore) {
	if client == nil || resp == nil || resp.IndexRequest == nil {
		return
	}
	req := Request{
		ProjectID: resp.IndexRequest.ProjectID,
		HostRoot:  resp.IndexRequest.HostRoot,
		Deep:      resp.IndexRequest.Deep,
	}
	if store != nil && req.ProjectID != "" {
		_ = store.SetProjectID(req.ProjectID)
	}
	RunAsync(client, req)
}

// MaybeStartFromHeartbeat processes pending index jobs returned by heartbeat.
func MaybeStartFromHeartbeat(client *api.Client, state *api.ConnectionState, store ProjectIDStore) {
	if client == nil || state == nil {
		return
	}
	if store != nil && state.ProjectID != "" {
		_ = store.SetProjectID(state.ProjectID)
	}
	for _, raw := range state.IndexRequests {
		req := Request{
			ProjectID: stringField(raw, "project_id"),
			HostRoot:  stringField(raw, "host_root"),
			Deep:      boolField(raw, "deep"),
		}
		if req.ProjectID != "" && req.HostRoot != "" {
			if store != nil {
				_ = store.SetProjectID(req.ProjectID)
			}
			RunAsync(client, req)
		}
	}
}

// PushDeletedPaths notifies backend that files were removed from the workspace.
func PushDeletedPaths(ctx context.Context, client *api.Client, req Request, relPaths []string) error {
	if client == nil || req.ProjectID == "" || req.HostRoot == "" || len(relPaths) == 0 {
		return nil
	}
	norm := make([]string, 0, len(relPaths))
	for _, rel := range relPaths {
		rel = strings.TrimPrefix(strings.ReplaceAll(rel, "\\", "/"), "/")
		if rel != "" {
			norm = append(norm, rel)
		}
	}
	if len(norm) == 0 {
		return nil
	}
	pushCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	_, err := client.PushIndexBatch(pushCtx, api.IndexPushRequest{
		ProjectID:    req.ProjectID,
		HostRoot:     req.HostRoot,
		DeletedPaths: norm,
		BatchIndex:   0,
		Done:         false,
		Deep:         false,
	})
	return err
}

// PushChangesForWorkspace uploads file deltas when project id is known.
func PushChangesForWorkspace(ctx context.Context, client *api.Client, store ProjectIDStore, hostRoot string, relPaths []string, deleted []string) {
	if client == nil || store == nil || hostRoot == "" {
		return
	}
	projectID := store.ProjectID()
	if projectID == "" {
		return
	}
	req := Request{ProjectID: projectID, HostRoot: hostRoot}
	go func() {
		pushCtx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
		defer cancel()
		if len(deleted) > 0 {
			if err := PushDeletedPaths(pushCtx, client, req, deleted); err != nil {
				logging.RateLimitedf("filedelete:"+projectID, 30*time.Second, "delete push failed: %v", err)
			}
		}
		if len(relPaths) > 0 {
			if err := PushFileChanges(pushCtx, client, req, relPaths); err != nil {
				logging.RateLimitedf("filepush:"+projectID, 30*time.Second, "file push failed: %v", err)
			}
		}
	}()
}

func stringField(m map[string]interface{}, key string) string {
	v, ok := m[key]
	if !ok || v == nil {
		return ""
	}
	switch t := v.(type) {
	case string:
		return t
	default:
		return fmt.Sprintf("%v", t)
	}
}

func boolField(m map[string]interface{}, key string) bool {
	v, ok := m[key]
	if !ok {
		return false
	}
	b, ok := v.(bool)
	return ok && b
}
