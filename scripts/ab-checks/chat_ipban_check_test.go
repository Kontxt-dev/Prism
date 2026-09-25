package chat

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/owncast/owncast/models"
	"github.com/owncast/owncast/persistence/authrepository"
	"github.com/owncast/owncast/persistence/configrepository"
)

// recordingIPBanAuthRepoForChat is a fake AuthRepository that never touches
// the real (cgo/sqlite) datastore. It tracks whether the chat websocket
// handshake used the shared IsRequestIPBanned helper.
type recordingIPBanAuthRepoForChat struct {
	authrepository.AuthRepository
	bannedIP           string
	calledHelperMethod bool
}

func (r *recordingIPBanAuthRepoForChat) IsRequestIPBanned(address string) bool {
	r.calledHelperMethod = true
	return address == r.bannedIP
}

// IsIPAddressBanned is also implemented (matching the banned IP) so a call
// site that hasn't been migrated to the shared helper yet still rejects the
// banned IP instead of panicking on a nil embedded interface.
// calledHelperMethod staying false is what actually fails this test.
func (r *recordingIPBanAuthRepoForChat) IsIPAddressBanned(address string) (bool, error) {
	return address == r.bannedIP, nil
}

// chatDisabledFalseConfig overrides only GetChatDisabled so the handshake
// reaches the IP-ban check instead of short-circuiting first.
type chatDisabledFalseConfig struct {
	configrepository.ConfigRepository
}

func (chatDisabledFalseConfig) GetChatDisabled() bool { return false }

// TestABCheckChatConnectionUsesSharedIPBanHelper verifies that the chat
// websocket handshake rejects a banned IP address using the same shared
// IsRequestIPBanned helper as the HTTP access-token gates, instead of a
// separately duplicated (and potentially inconsistent) check.
func TestABCheckChatConnectionUsesSharedIPBanHelper(t *testing.T) {
	fakeAuth := &recordingIPBanAuthRepoForChat{bannedIP: "8.8.4.4"}
	chatSvc := New(Deps{
		GetStatus:        func() models.Status { return models.Status{} },
		ConfigRepository: chatDisabledFalseConfig{},
		AuthRepository:   fakeAuth,
	})

	req := httptest.NewRequest(http.MethodGet, "/ws", nil)
	req.RemoteAddr = "8.8.4.4:4444"
	rec := httptest.NewRecorder()

	chatSvc.HandleClientConnection(rec, req)

	if rec.Code != http.StatusForbidden {
		t.Fatalf("banned IP: status = %d, want %d", rec.Code, http.StatusForbidden)
	}
	if !fakeAuth.calledHelperMethod {
		t.Fatal("expected the chat websocket handshake to use the shared IsRequestIPBanned helper")
	}
}
