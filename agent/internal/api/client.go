package api

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

const Version = "1.0.0"

type Client struct {
	baseURL   string
	token     string
	http      *http.Client
	batchHTTP *http.Client
}

func New(baseURL, token string) *Client {
	transport := &http.Transport{
		MaxIdleConns:    10,
		IdleConnTimeout: 90 * time.Second,
	}
	return &Client{
		baseURL: baseURL,
		token:   token,
		http: &http.Client{
			Timeout:   45 * time.Second,
			Transport: transport,
		},
		batchHTTP: &http.Client{
			Timeout:   10 * time.Minute,
			Transport: transport,
		},
	}
}

func (c *Client) SetToken(token string) {
	c.token = token
}

type ClaimRequest struct {
	Code         string         `json:"code"`
	Hostname     string         `json:"hostname"`
	AgentVersion string         `json:"agent_version"`
	SystemInfo   map[string]any `json:"system_info"`
}

type ClaimResponse struct {
	ID          string `json:"id"`
	DeviceToken string `json:"device_token"`
	Name        string `json:"name"`
}

type HeartbeatRequest struct {
	AgentVersion string           `json:"agent_version"`
	SystemInfo   map[string]any   `json:"system_info"`
	Repos        []map[string]any `json:"repos"`
}

type HeartbeatResponse struct {
	DeviceID string         `json:"device_id"`
	Command  map[string]any `json:"command"`
}

type BatchRequest struct {
	ProjectID       string         `json:"project_id"`
	MerkleRoot      string         `json:"merkle_root"`
	IndexGeneration int            `json:"index_generation"`
	BatchSeq        int            `json:"batch_seq"`
	Status          string         `json:"status"`
	HasMore         bool           `json:"has_more"`
	Upserts         map[string]any `json:"upserts"`
	Deletes         map[string]any `json:"deletes"`
	Renames         []any          `json:"renames"`
	Vectors         []any          `json:"vectors"`
}

type BatchResponse struct {
	Applied         bool   `json:"applied"`
	IndexGeneration int    `json:"index_generation"`
	FileCount       int    `json:"file_count"`
	SymbolCount     int    `json:"symbol_count"`
	IndexStatus     string `json:"index_status"`
}

func (c *Client) ClaimPairing(baseURL string, req ClaimRequest) (*ClaimResponse, error) {
	body, err := json.Marshal(req)
	if err != nil {
		return nil, err
	}
	url := fmt.Sprintf("%s/api/v1/agent/pair/claim", baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("pairing failed (%d): %s", resp.StatusCode, string(raw))
	}
	var parsed ClaimResponse
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, err
	}
	if parsed.DeviceToken == "" {
		return nil, fmt.Errorf("pairing response missing device token")
	}
	return &parsed, nil
}

func (c *Client) Heartbeat(req HeartbeatRequest) (*HeartbeatResponse, error) {
	body, err := json.Marshal(req)
	if err != nil {
		return nil, err
	}
	url := fmt.Sprintf("%s/api/v1/agent/heartbeat", c.baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("heartbeat failed (%d): %s", resp.StatusCode, string(raw))
	}
	var parsed HeartbeatResponse
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, err
	}
	return &parsed, nil
}

func (c *Client) GetRemoteHashes(projectID string) (map[string]string, error) {
	url := fmt.Sprintf("%s/api/v1/agent/projects/%s/remote-hashes", c.baseURL, projectID)
	httpReq, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("remote hashes failed (%d): %s", resp.StatusCode, string(raw))
	}
	var parsed map[string]string
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, err
	}
	return parsed, nil
}

func (c *Client) SendBatch(req BatchRequest) (*BatchResponse, error) {
	body, err := json.Marshal(req)
	if err != nil {
		return nil, err
	}
	url := fmt.Sprintf("%s/api/v1/agent/index/batch", c.baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.batchHTTP.Do(httpReq)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("batch failed (%d): %s", resp.StatusCode, string(raw))
	}
	var parsed BatchResponse
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, err
	}
	return &parsed, nil
}

type IndexFailureRequest struct {
	ProjectID string `json:"project_id"`
	Error     string `json:"error"`
}

func (c *Client) ReportIndexFailure(projectID, message string) error {
	body, err := json.Marshal(IndexFailureRequest{
		ProjectID: projectID,
		Error:     message,
	})
	if err != nil {
		return err
	}
	url := fmt.Sprintf("%s/api/v1/agent/index/failure", c.baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		raw, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("index failure report failed (%d): %s", resp.StatusCode, string(raw))
	}
	return nil
}

type IndexCompleteRequest struct {
	ProjectID       string `json:"project_id"`
	IndexGeneration int    `json:"index_generation"`
	MerkleRoot      string `json:"merkle_root"`
	BatchSeq        int    `json:"batch_seq,omitempty"`
}

func (c *Client) ReportIndexComplete(projectID string, indexGeneration int, merkleRoot string, batchSeq int) error {
	body, err := json.Marshal(IndexCompleteRequest{
		ProjectID:       projectID,
		IndexGeneration: indexGeneration,
		MerkleRoot:      merkleRoot,
		BatchSeq:        batchSeq,
	})
	if err != nil {
		return err
	}
	url := fmt.Sprintf("%s/api/v1/agent/index/complete", c.baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.batchHTTP.Do(httpReq)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		raw, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("index complete report failed (%d): %s", resp.StatusCode, string(raw))
	}
	return nil
}

type ContextRequest struct {
	ProjectID               string `json:"project_id,omitempty"`
	Query                   string `json:"query"`
	Limit                   int    `json:"limit,omitempty"`
	Provider                string `json:"provider,omitempty"`
	ExternalConversationID  string `json:"external_conversation_id,omitempty"`
}

type ContextResponse struct {
	SessionID       string         `json:"session_id"`
	ProjectID       string         `json:"project_id"`
	ProjectName     string         `json:"project_name"`
	Query           string         `json:"query"`
	FormattedPrompt string         `json:"formatted_prompt"`
	Confidence      float64        `json:"confidence"`
	QueryClass      string         `json:"query_class"`
	Answerability   map[string]any `json:"answerability"`
	Pack            map[string]any `json:"pack"`
	RetrievalTrace  map[string]any `json:"retrieval_trace"`
}

// AnswerablePtr returns answerability.answerable when present.
func (r *ContextResponse) AnswerablePtr() *bool {
	if r == nil || r.Answerability == nil {
		return nil
	}
	v, ok := r.Answerability["answerable"]
	if !ok || v == nil {
		return nil
	}
	b, ok := v.(bool)
	if !ok {
		return nil
	}
	return &b
}

// PrimaryPaths extracts up to 12 file paths from pack.primary_evidence.
func (r *ContextResponse) PrimaryPaths() []string {
	if r == nil || r.Pack == nil {
		return nil
	}
	raw, _ := r.Pack["primary_evidence"].([]any)
	out := make([]string, 0, len(raw))
	for _, item := range raw {
		m, ok := item.(map[string]any)
		if !ok {
			continue
		}
		p, _ := m["file_path"].(string)
		if p == "" {
			p, _ = m["path"].(string)
		}
		if p != "" {
			out = append(out, p)
		}
	}
	return out
}

// PackHash returns retrieval_trace.pack_hash when present.
func (r *ContextResponse) PackHash() string {
	if r == nil || r.RetrievalTrace == nil {
		return ""
	}
	h, _ := r.RetrievalTrace["pack_hash"].(string)
	return h
}

func (c *Client) FetchContext(req ContextRequest) (*ContextResponse, error) {
	if req.Limit == 0 {
		req.Limit = 12
	}
	body, err := json.Marshal(req)
	if err != nil {
		return nil, err
	}
	url := fmt.Sprintf("%s/api/v1/agent/context", c.baseURL)
	httpReq, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.token)
	httpReq.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(httpReq)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("context failed (%d): %s", resp.StatusCode, string(raw))
	}
	var parsed ContextResponse
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return nil, err
	}
	return &parsed, nil
}
