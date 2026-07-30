package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"

	"github.com/prism-app/prism-agent/internal/contextbridge"
)

// Minimal MCP stdio server exposing prism_context for Cursor / Claude Code.

type rpcRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      any             `json:"id"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params"`
}

type rpcResponse struct {
	JSONRPC string  `json:"jsonrpc"`
	ID      any     `json:"id,omitempty"`
	Result  any     `json:"result,omitempty"`
	Error   *rpcErr `json:"error,omitempty"`
}

type rpcErr struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

func main() {
	in := bufio.NewReader(os.Stdin)
	for {
		line, err := in.ReadBytes('\n')
		if err != nil {
			if err == io.EOF {
				return
			}
			return
		}
		line = trimSpaceBytes(line)
		if len(line) == 0 {
			continue
		}
		var req rpcRequest
		if err := json.Unmarshal(line, &req); err != nil {
			continue
		}
		writeRPC(handle(req))
	}
}

func handle(req rpcRequest) rpcResponse {
	switch req.Method {
	case "initialize":
		return rpcResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]any{
				"protocolVersion": "2024-11-05",
				"capabilities": map[string]any{
					"tools": map[string]any{},
				},
				"serverInfo": map[string]any{
					"name":    "prism",
					"version": "1.0.0",
				},
			},
		}
	case "notifications/initialized", "initialized":
		return rpcResponse{}
	case "tools/list":
		return rpcResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]any{
				"tools": []map[string]any{
					{
						"name":        "prism_context",
						"description": "Fetch codebase-grounded Prism context for a user query. Call this before answering implementation or architecture questions about the project.",
						"inputSchema": map[string]any{
							"type": "object",
							"properties": map[string]any{
								"query": map[string]any{
									"type":        "string",
									"description": "The user's exact question",
								},
								"project_id": map[string]any{
									"type":        "string",
									"description": "Optional Prism project UUID",
								},
							},
							"required": []string{"query"},
						},
					},
				},
			},
		}
	case "tools/call":
		var params struct {
			Name      string         `json:"name"`
			Arguments map[string]any `json:"arguments"`
		}
		_ = json.Unmarshal(req.Params, &params)
		if params.Name != "prism_context" {
			return rpcResponse{
				JSONRPC: "2.0",
				ID:      req.ID,
				Error:   &rpcErr{Code: -32601, Message: "unknown tool"},
			}
		}
		query, _ := params.Arguments["query"].(string)
		projectID, _ := params.Arguments["project_id"].(string)
		provider := strings.TrimSpace(os.Getenv("PRISM_PROVIDER"))
		if provider == "" {
			provider = "cursor"
		}
		text, _ := contextbridge.FetchFormattedPrompt(query, projectID, provider)
		if text == "" {
			text = "(Prism auto-attach is off or no context was found for this query.)"
		}
		return rpcResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Result: map[string]any{
				"content": []map[string]any{
					{"type": "text", "text": text},
				},
			},
		}
	case "ping":
		return rpcResponse{JSONRPC: "2.0", ID: req.ID, Result: map[string]any{}}
	default:
		if req.ID == nil {
			return rpcResponse{}
		}
		return rpcResponse{
			JSONRPC: "2.0",
			ID:      req.ID,
			Error:   &rpcErr{Code: -32601, Message: fmt.Sprintf("method not found: %s", req.Method)},
		}
	}
}

func writeRPC(resp rpcResponse) {
	if resp.JSONRPC == "" && resp.ID == nil && resp.Result == nil && resp.Error == nil {
		return
	}
	if resp.JSONRPC == "" {
		resp.JSONRPC = "2.0"
	}
	data, err := json.Marshal(resp)
	if err != nil {
		return
	}
	data = append(data, '\n')
	_, _ = os.Stdout.Write(data)
	_ = os.Stdout.Sync() // critical: when stdout is piped, Go buffers; Cursor waits forever without flush
}

func trimSpaceBytes(b []byte) []byte {
	return []byte(strings.TrimSpace(string(b)))
}
