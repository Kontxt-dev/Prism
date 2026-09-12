package wsclient

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func TestToWebSocketURL(t *testing.T) {
	cases := map[string]string{
		"http://backend:8000":   "ws://backend:8000/api/v1/agent/ws",
		"https://api.prism.dev": "wss://api.prism.dev/api/v1/agent/ws",
		"http://backend:8000/":  "ws://backend:8000/api/v1/agent/ws",
	}
	for in, want := range cases {
		got, err := toWebSocketURL(in)
		if err != nil {
			t.Fatalf("toWebSocketURL(%q) error: %v", in, err)
		}
		if got != want {
			t.Fatalf("toWebSocketURL(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestServe_RequestReplyRoundTrip(t *testing.T) {
	var upgrader websocket.Upgrader
	serverDone := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer close(serverDone)
		conn, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			t.Errorf("server upgrade failed: %v", err)
			return
		}
		defer conn.Close()

		if err := conn.WriteJSON(map[string]any{
			"id":     "req-1",
			"type":   "list_files",
			"params": map[string]any{"project_id": "p1"},
		}); err != nil {
			t.Errorf("server write failed: %v", err)
			return
		}

		conn.SetReadDeadline(time.Now().Add(5 * time.Second))
		var reply map[string]any
		if err := conn.ReadJSON(&reply); err != nil {
			t.Errorf("server read reply failed: %v", err)
			return
		}
		if reply["id"] != "req-1" || reply["ok"] != true {
			t.Errorf("unexpected reply: %+v", reply)
		}
	}))
	defer server.Close()

	wsURL := "ws" + server.URL[len("http"):]
	clientConn, _, err := websocket.DefaultDialer.Dial(wsURL, nil)
	if err != nil {
		t.Fatalf("client dial failed: %v", err)
	}
	defer clientConn.Close()

	handlers := map[string]Handler{
		"list_files": func(params json.RawMessage) (any, error) {
			return map[string]any{"paths": []string{"a.go"}}, nil
		},
	}

	stop := make(chan struct{})
	done := make(chan error, 1)
	go func() { done <- Serve(clientConn, handlers, stop) }()

	// Wait for the server to have read the reply (not just for the handler
	// to run) before tearing down, otherwise closing `stop` can race the
	// in-flight reply write.
	select {
	case <-serverDone:
	case <-time.After(5 * time.Second):
		t.Fatal("server did not complete the round trip")
	}

	close(stop)
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatal("Serve did not return after stop was closed")
	}
}
