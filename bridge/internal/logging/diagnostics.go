package logging

import (
	"sync"
	"time"
)

// Diagnostics holds live Bridge state for /health and logs.
type Diagnostics struct {
	DaemonStartedAt time.Time `json:"daemon_started_at"`
	BridgeVersion   string    `json:"bridge_version"`
	LogPath         string    `json:"log_path"`

	Paired        bool   `json:"paired"`
	MCPConfigured bool   `json:"mcp_configured"`
	MCPPath       string `json:"mcp_path,omitempty"`
	MCPURL        string `json:"mcp_url,omitempty"`

	ActiveWorkspace string `json:"active_workspace,omitempty"`

	LastEventSentAt    *time.Time `json:"last_event_sent_at,omitempty"`
	LastEventType      string     `json:"last_event_type,omitempty"`
	LastEventError     string     `json:"last_event_error,omitempty"`
	LastHeartbeatAt    *time.Time `json:"last_heartbeat_at,omitempty"`
	LastHeartbeatError string     `json:"last_heartbeat_error,omitempty"`
}

var (
	diagMu sync.RWMutex
	diag   Diagnostics
)

// InitDiagnostics sets session metadata at daemon start.
func InitDiagnostics(version, logPath string) {
	diagMu.Lock()
	defer diagMu.Unlock()
	diag = Diagnostics{
		DaemonStartedAt: time.Now().UTC(),
		BridgeVersion:   version,
		LogPath:         logPath,
	}
}

// Snapshot returns a copy of current diagnostics.
func Snapshot() Diagnostics {
	diagMu.RLock()
	defer diagMu.Unlock()
	out := diag
	if diag.LastEventSentAt != nil {
		t := *diag.LastEventSentAt
		out.LastEventSentAt = &t
	}
	if diag.LastHeartbeatAt != nil {
		t := *diag.LastHeartbeatAt
		out.LastHeartbeatAt = &t
	}
	return out
}

func SetPaired(v bool) {
	diagMu.Lock()
	diag.Paired = v
	diagMu.Unlock()
}

func SetMCPConfigured(configured bool, path, url string) {
	diagMu.Lock()
	diag.MCPConfigured = configured
	diag.MCPPath = path
	diag.MCPURL = url
	diagMu.Unlock()
}

func SetActiveWorkspace(path string) {
	diagMu.Lock()
	diag.ActiveWorkspace = path
	diagMu.Unlock()
}

func RecordEventSent(eventType string, err error) {
	now := time.Now().UTC()
	diagMu.Lock()
	defer diagMu.Unlock()
	diag.LastEventSentAt = &now
	diag.LastEventType = eventType
	if err != nil {
		diag.LastEventError = err.Error()
	} else {
		diag.LastEventError = ""
	}
}

func RecordHeartbeat(err error) {
	now := time.Now().UTC()
	diagMu.Lock()
	defer diagMu.Unlock()
	diag.LastHeartbeatAt = &now
	if err != nil {
		diag.LastHeartbeatError = err.Error()
	} else {
		diag.LastHeartbeatError = ""
	}
}
