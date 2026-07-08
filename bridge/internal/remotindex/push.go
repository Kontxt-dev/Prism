// Package remotindex pushes local project scans to the Prism backend for cross-device indexing.
package remotindex

import (
	"context"
	"encoding/base64"
	"fmt"
	"log"
	"sync"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/codescan"
)

var inFlight sync.Map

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

	batches := codescan.SplitBySize(files, 3*1024*1024)
	total := len(batches)

	for i, batch := range batches {
		entries := make([]api.IndexFileEntry, 0, len(batch))
		for _, f := range batch {
			entries = append(entries, api.IndexFileEntry{
				Path:         f.Path,
				Language:     f.Language,
				ContentHash:  f.ContentHash,
				ContentBase64: base64.StdEncoding.EncodeToString(f.Content),
			})
		}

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
			log.Printf("remotindex failed: %v", err)
		}
	}()
}

// MaybeStartFromEvent checks an event response for a remote index request.
func MaybeStartFromEvent(client *api.Client, resp *api.BridgeEventResponse) {
	if client == nil || resp == nil || resp.IndexRequest == nil {
		return
	}
	req := Request{
		ProjectID: resp.IndexRequest.ProjectID,
		HostRoot:  resp.IndexRequest.HostRoot,
		Deep:      resp.IndexRequest.Deep,
	}
	RunAsync(client, req)
}

// MaybeStartFromHeartbeat processes pending index jobs returned by heartbeat.
func MaybeStartFromHeartbeat(client *api.Client, state *api.ConnectionState) {
	if client == nil || state == nil {
		return
	}
	for _, raw := range state.IndexRequests {
		req := Request{
			ProjectID: stringField(raw, "project_id"),
			HostRoot:  stringField(raw, "host_root"),
			Deep:      boolField(raw, "deep"),
		}
		if req.ProjectID != "" && req.HostRoot != "" {
			RunAsync(client, req)
		}
	}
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
