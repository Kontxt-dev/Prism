package middleware

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/owncast/owncast/models"
	"github.com/owncast/owncast/persistence/authrepository"
	"github.com/owncast/owncast/persistence/userrepository"
)

// recordingIPBanAuthRepo is a fake AuthRepository that never touches the
// real (cgo/sqlite) datastore. It tracks whether callers used the shared
// IsRequestIPBanned helper (rather than continuing to duplicate the
// IsIPAddressBanned + error-handling dance inline at each call site).
type recordingIPBanAuthRepo struct {
	authrepository.AuthRepository
	bannedIP           string
	calledHelperMethod bool
}

func (r *recordingIPBanAuthRepo) IsRequestIPBanned(address string) bool {
	r.calledHelperMethod = true
	return address == r.bannedIP
}

// IsIPAddressBanned is also implemented (matching the banned IP) so that a
// call site which hasn't been migrated to the shared helper yet still
// rejects the banned IP instead of panicking on a nil embedded interface.
// calledHelperMethod staying false in that case is what actually fails the
// "uses the shared helper" assertions below.
func (r *recordingIPBanAuthRepo) IsIPAddressBanned(address string) (bool, error) {
	return address == r.bannedIP, nil
}

type ipBanTestUserRepository struct {
	userrepository.UserRepository
	user *models.User
}

func (r ipBanTestUserRepository) GetUserByToken(string) *models.User { return r.user }

// TestABCheckModerationGateRejectsBannedIP verifies that the moderation-
// scoped access token gate rejects a request from a banned IP address even
// though the caller holds an otherwise-valid moderator access token, and
// that it does so via the shared IsRequestIPBanned helper rather than a
// separate, potentially-inconsistent check.
func TestABCheckModerationGateRejectsBannedIP(t *testing.T) {
	moderator := &models.User{ID: "mod-1", Scopes: []string{models.ModeratorScopeKey}}
	fakeAuth := &recordingIPBanAuthRepo{bannedIP: "6.6.6.6"}
	mw := &Middleware{
		userRepository: ipBanTestUserRepository{user: moderator},
		authRepository: fakeAuth,
	}

	handlerCalled := false
	handler := mw.RequireUserModerationScopeAccesstoken(func(w http.ResponseWriter, r *http.Request) {
		handlerCalled = true
	})

	req := httptest.NewRequest(http.MethodPost, "/api/chat/messagevisibility?accessToken=token", nil)
	req.RemoteAddr = "6.6.6.6:54321"
	rec := httptest.NewRecorder()

	handler(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("banned IP: status = %d, want %d", rec.Code, http.StatusUnauthorized)
	}
	if handlerCalled {
		t.Fatal("banned IP: handler must not run")
	}
	if !fakeAuth.calledHelperMethod {
		t.Fatal("expected the moderation gate to use the shared IsRequestIPBanned helper")
	}
}

// TestABCheckModerationGateAllowsNonBannedIP is the regression counterpart:
// a valid moderator token from a non-banned IP must still work.
func TestABCheckModerationGateAllowsNonBannedIP(t *testing.T) {
	moderator := &models.User{ID: "mod-1", Scopes: []string{models.ModeratorScopeKey}}
	fakeAuth := &recordingIPBanAuthRepo{bannedIP: "6.6.6.6"}
	mw := &Middleware{
		userRepository: ipBanTestUserRepository{user: moderator},
		authRepository: fakeAuth,
	}

	handlerCalled := false
	handler := mw.RequireUserModerationScopeAccesstoken(func(w http.ResponseWriter, r *http.Request) {
		handlerCalled = true
	})

	req := httptest.NewRequest(http.MethodPost, "/api/chat/messagevisibility?accessToken=token", nil)
	req.RemoteAddr = "1.2.3.4:54321"
	rec := httptest.NewRecorder()

	handler(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("non-banned IP: status = %d, want %d", rec.Code, http.StatusOK)
	}
	if !handlerCalled {
		t.Fatal("non-banned IP: handler must run")
	}
}

// TestABCheckUserAccessTokenGateUsesSharedIPBanHelper verifies that the
// regular viewer access-token gate was migrated to the same shared helper
// (rather than only the moderation gate learning about IP bans).
func TestABCheckUserAccessTokenGateUsesSharedIPBanHelper(t *testing.T) {
	viewer := &models.User{ID: "viewer-1"}
	fakeAuth := &recordingIPBanAuthRepo{bannedIP: "9.9.9.9"}
	mw := &Middleware{
		userRepository: ipBanTestUserRepository{user: viewer},
		authRepository: fakeAuth,
	}

	handlerCalled := false
	handler := mw.RequireUserAccessToken(func(u models.User, w http.ResponseWriter, r *http.Request) {
		handlerCalled = true
	})

	req := httptest.NewRequest(http.MethodGet, "/api/some/endpoint?accessToken=token", nil)
	req.RemoteAddr = "9.9.9.9:1111"
	rec := httptest.NewRecorder()

	handler(rec, req)

	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("banned IP: status = %d, want %d", rec.Code, http.StatusUnauthorized)
	}
	if handlerCalled {
		t.Fatal("banned IP: handler must not run")
	}
	if !fakeAuth.calledHelperMethod {
		t.Fatal("expected the user access-token gate to use the shared IsRequestIPBanned helper")
	}
}
