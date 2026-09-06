// Package wsclient is the agent side of the live backend<->agent RPC
// channel: the backend pushes read_file/list_files requests over this
// socket and the agent replies. The agent never initiates a request here.
package wsclient

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"
)

// Handler answers one request's params and returns the data to send back,
// or an error whose message becomes the reply's error string.
type Handler func(params json.RawMessage) (any, error)

type inboundMessage struct {
	ID     string          `json:"id"`
	Type   string          `json:"type"`
	Params json.RawMessage `json:"params"`
}

type outboundMessage struct {
	ID    string `json:"id"`
	OK    bool   `json:"ok"`
	Data  any    `json:"data,omitempty"`
	Error string `json:"error,omitempty"`
}

// Connect dials the backend's agent WebSocket endpoint using the same
// device token every other agent HTTP route authenticates with.
func Connect(apiURL, token string) (*websocket.Conn, error) {
	wsURL, err := toWebSocketURL(apiURL)
	if err != nil {
		return nil, err
	}
	header := http.Header{}
	header.Set("Authorization", "Bearer "+token)
	dialer := websocket.Dialer{HandshakeTimeout: 10 * time.Second}
	conn, _, err := dialer.Dial(wsURL, header)
	if err != nil {
		return nil, err
	}
	return conn, nil
}

func toWebSocketURL(apiURL string) (string, error) {
	parsed, err := url.Parse(apiURL)
	if err != nil {
		return "", fmt.Errorf("invalid api url: %w", err)
	}
	switch strings.ToLower(parsed.Scheme) {
	case "https":
		parsed.Scheme = "wss"
	default:
		parsed.Scheme = "ws"
	}
	parsed.Path = strings.TrimRight(parsed.Path, "/") + "/api/v1/agent/ws"
	return parsed.String(), nil
}

// Serve runs the read loop for one connection: every inbound message is a
// request from the backend, dispatched by Type to a handler, and answered
// with a reply carrying the same ID. It returns when the socket errors,
// closes, or stop is signalled.
func Serve(conn *websocket.Conn, handlers map[string]Handler, stop <-chan struct{}) error {
	done := make(chan struct{})
	go func() {
		select {
		case <-stop:
			_ = conn.Close()
		case <-done:
		}
	}()
	defer close(done)

	// gorilla/websocket allows only one concurrent writer per connection;
	// handlers run concurrently (one request must not block the next), so
	// their replies are serialized through this mutex.
	var writeMu sync.Mutex
	writeJSON := func(v any) error {
		writeMu.Lock()
		defer writeMu.Unlock()
		return conn.WriteJSON(v)
	}

	for {
		_, raw, err := conn.ReadMessage()
		if err != nil {
			return err
		}
		var msg inboundMessage
		if err := json.Unmarshal(raw, &msg); err != nil {
			continue
		}
		go dispatch(writeJSON, handlers, msg)
	}
}

func dispatch(writeJSON func(any) error, handlers map[string]Handler, msg inboundMessage) {
	handler, ok := handlers[msg.Type]
	if !ok {
		_ = writeJSON(outboundMessage{ID: msg.ID, OK: false, Error: "unknown request type: " + msg.Type})
		return
	}
	data, err := handler(msg.Params)
	if err != nil {
		_ = writeJSON(outboundMessage{ID: msg.ID, OK: false, Error: err.Error()})
		return
	}
	_ = writeJSON(outboundMessage{ID: msg.ID, OK: true, Data: data})
}
