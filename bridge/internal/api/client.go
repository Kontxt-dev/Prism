// Package api provides a typed HTTP client for the Prism API.
package api

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

const defaultTimeout = 15 * time.Second

// Client is a typed Prism API client.
type Client struct {
	base       string
	httpClient *http.Client
	token      string // device_token (after login)
}

// NewClient creates an API client for the given base URL.
func NewClient(baseURL string) *Client {
	return &Client{
		base:       baseURL,
		httpClient: &http.Client{Timeout: defaultTimeout},
	}
}

// WithToken sets the device token for authenticated requests.
func (c *Client) WithToken(token string) *Client {
	c.token = token
	return c
}

// ── Pairing exchange ─────────────────────────────────────────────────────────

type PairExchangeRequest struct {
	PairingCode   string `json:"pairing_code"`
	DeviceName    string `json:"device_name"`
	ConnectorSlug string `json:"connector_slug"`
}

type MCPConfig struct {
	MCPServers map[string]MCPServer `json:"mcpServers"`
}

type MCPServer struct {
	URL     string            `json:"url"`
	Headers map[string]string `json:"headers"`
}

type PairExchangeResponse struct {
	DeviceToken string    `json:"device_token"`
	MCPConfig   MCPConfig `json:"mcp_config"`
	APIURL      string    `json:"api_url"`
}

func (c *Client) ExchangePairingCode(ctx context.Context, req PairExchangeRequest) (*PairExchangeResponse, error) {
	var resp PairExchangeResponse
	err := c.post(ctx, "/api/v1/connections/pair/exchange", req, &resp)
	return &resp, err
}

// ── Bridge register ──────────────────────────────────────────────────────────

type RegisterRequest struct {
	DeviceToken   string `json:"device_token"`
	DeviceName    string `json:"device_name"`
	ConnectorSlug string `json:"connector_slug"`
}

func (c *Client) Register(ctx context.Context, req RegisterRequest) error {
	return c.post(ctx, "/api/v1/connections/bridge/register", req, nil)
}

// ── Heartbeat ────────────────────────────────────────────────────────────────

type HeartbeatRequest struct {
	DeviceToken string `json:"device_token"`
}

func (c *Client) Heartbeat(ctx context.Context) (*ConnectionState, error) {
	if c.token == "" {
		return nil, fmt.Errorf("no device token configured")
	}
	var resp ConnectionState
	err := c.post(ctx, "/api/v1/connections/bridge/heartbeat", HeartbeatRequest{DeviceToken: c.token}, &resp)
	return &resp, err
}

func (c *Client) PushIndexBatch(ctx context.Context, req IndexPushRequest) (*IndexPushResponse, error) {
	if c.token == "" {
		return nil, fmt.Errorf("no device token configured")
	}
	req.DeviceToken = c.token
	var resp IndexPushResponse
	err := c.postWithTimeout(ctx, "/api/v1/bridge/index/push", req, &resp, 2*time.Minute)
	return &resp, err
}

// ── Events ───────────────────────────────────────────────────────────────────

type BridgeEvent struct {
	EventType   string                 `json:"event_type"`
	DeviceToken string                 `json:"device_token"`
	ProjectRoot string                 `json:"project_root,omitempty"`
	Payload     map[string]interface{} `json:"payload,omitempty"`
}

type BridgeEventBatch struct {
	Events []BridgeEvent `json:"events"`
}

type BridgeEventResponse struct {
	Accepted     int          `json:"accepted"`
	ProjectID    string       `json:"project_id,omitempty"`
	Message      string       `json:"message"`
	IndexRequest *IndexRequest `json:"index_request,omitempty"`
}

type IndexRequest struct {
	ProjectID string `json:"project_id"`
	HostRoot  string `json:"host_root"`
	Deep      bool   `json:"deep"`
}

type ConnectionState struct {
	ConnectorSlug string                   `json:"connector_slug"`
	Status        string                   `json:"status"`
	DeviceName    string                   `json:"device_name,omitempty"`
	ProjectID     string                   `json:"project_id,omitempty"`
	IndexRequests []map[string]interface{} `json:"index_requests"`
}

type IndexFileEntry struct {
	Path          string `json:"path"`
	Language      string `json:"language,omitempty"`
	ContentHash   string `json:"content_hash"`
	ContentBase64 string `json:"content_b64,omitempty"`
}

type IndexPushRequest struct {
	DeviceToken   string           `json:"device_token"`
	ProjectID     string           `json:"project_id"`
	HostRoot      string           `json:"host_root"`
	Files         []IndexFileEntry `json:"files"`
	DeletedPaths  []string         `json:"deleted_paths,omitempty"`
	BatchIndex    int              `json:"batch_index"`
	TotalBatches  int              `json:"total_batches,omitempty"`
	Done          bool             `json:"done"`
	Deep          bool             `json:"deep"`
}

type IndexPushResponse struct {
	Accepted    int    `json:"accepted"`
	ProjectID   string `json:"project_id"`
	FileCount   int    `json:"file_count"`
	IndexStatus string `json:"index_status"`
	Message     string `json:"message"`
}

func (c *Client) SendEvent(ctx context.Context, event BridgeEvent) (*BridgeEventResponse, error) {
	var resp BridgeEventResponse
	err := c.post(ctx, "/api/v1/bridge/events", event, &resp)
	return &resp, err
}

func (c *Client) SendEventBatch(ctx context.Context, events []BridgeEvent) (*BridgeEventResponse, error) {
	var resp BridgeEventResponse
	err := c.post(ctx, "/api/v1/bridge/events/batch", BridgeEventBatch{Events: events}, &resp)
	return &resp, err
}

// ── HTTP helpers ─────────────────────────────────────────────────────────────

func (c *Client) post(ctx context.Context, path string, body, out interface{}) error {
	return c.postWithTimeout(ctx, path, body, out, defaultTimeout)
}

func (c *Client) postWithTimeout(ctx context.Context, path string, body, out interface{}, timeout time.Duration) error {
	data, err := json.Marshal(body)
	if err != nil {
		return fmt.Errorf("marshal: %w", err)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.base+path, bytes.NewReader(data))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("ngrok-skip-browser-warning", "1")
	if c.token != "" {
		req.Header.Set("X-Prism-Token", c.token)
	}

	httpClient := c.httpClient
	if timeout != defaultTimeout {
		httpClient = &http.Client{Timeout: timeout}
	}

	resp, err := httpClient.Do(req)
	if err != nil {
		return fmt.Errorf("POST %s: %w", path, err)
	}
	defer resp.Body.Close()

	respBody, _ := io.ReadAll(io.LimitReader(resp.Body, 64*1024))

	if resp.StatusCode >= 400 {
		return fmt.Errorf("POST %s → %d: %s", path, resp.StatusCode, truncateForError(string(respBody), 512))
	}

	if out != nil && len(respBody) > 0 {
		if err := json.Unmarshal(respBody, out); err != nil {
			return fmt.Errorf("unmarshal response: %w", err)
		}
	}
	return nil
}

func truncateForError(s string, max int) string {
	if max <= 0 || len(s) <= max {
		return s
	}
	return s[:max] + "…(truncated)"
}

func (c *Client) ReportIndexError(ctx context.Context, projectID, message string) error {
	if c.token == "" {
		return fmt.Errorf("no device token configured")
	}
	body := map[string]string{
		"device_token": c.token,
		"project_id":   projectID,
		"message":      truncateForError(message, 2000),
	}
	return c.post(ctx, "/api/v1/bridge/index/error", body, nil)
}
