package hooks

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"time"
)

// NotifyWorkspace posts a workspace event to the local Bridge daemon.
func NotifyWorkspace(port int, workspace, event, filePath string) error {
	if workspace == "" {
		return fmt.Errorf("workspace path is required")
	}
	if event == "" {
		event = "workspace_opened"
	}

	body := map[string]string{
		"workspace": workspace,
		"event":     event,
	}
	if filePath != "" {
		body["path"] = filePath
	}
	payload, err := json.Marshal(body)
	if err != nil {
		return err
	}

	client := &http.Client{Timeout: 5 * time.Second}
	req, err := http.NewRequest(http.MethodPost, NotifyURL(port), bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := client.Do(req)
	if err != nil {
		return fmt.Errorf("bridge notify: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return fmt.Errorf("bridge notify: HTTP %d", resp.StatusCode)
	}
	return nil
}
