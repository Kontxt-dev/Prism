package daemonnotify

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"time"
)

const DefaultPort = 3737

// Post sends a workspace sync event to the local Bridge daemon.
func Post(port int, workspacePath, event, source string) error {
	if port == 0 {
		port = DefaultPort
	}
	if event == "" {
		event = "workspace_opened"
	}
	if source == "" {
		source = "sync-workspace"
	}
	body, err := json.Marshal(map[string]string{
		"workspace": workspacePath,
		"event":     event,
		"source":    source,
	})
	if err != nil {
		return err
	}
	client := &http.Client{Timeout: 5 * time.Second}
	resp, err := client.Post(
		fmt.Sprintf("http://127.0.0.1:%d/v1/notify", port),
		"application/json",
		bytes.NewReader(body),
	)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return fmt.Errorf("notify failed: HTTP %d", resp.StatusCode)
	}
	return nil
}
