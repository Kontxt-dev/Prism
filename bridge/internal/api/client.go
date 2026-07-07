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

func (c *Client) Heartbeat(ctx context.Context) error {
	if c.token == "" {
		return fmt.Errorf("no device token configured")
	}
	return c.post(ctx, "/api/v1/connections/bridge/heartbeat", HeartbeatRequest{DeviceToken: c.token}, nil)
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
	Accepted  int    `json:"accepted"`
	ProjectID string `json:"project_id,omitempty"`
	Message   string `json:"message"`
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

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return fmt.Errorf("POST %s: %w", path, err)
	}
	defer resp.Body.Close()

	respBody, _ := io.ReadAll(resp.Body)

	if resp.StatusCode >= 400 {
		return fmt.Errorf("POST %s → %d: %s", path, resp.StatusCode, string(respBody))
	}

	if out != nil && len(respBody) > 0 {
		if err := json.Unmarshal(respBody, out); err != nil {
			return fmt.Errorf("unmarshal response: %w", err)
		}
	}
	return nil
}
