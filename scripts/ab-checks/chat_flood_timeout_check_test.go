package chat

import (
	"testing"
	"time"

	"github.com/owncast/owncast/models"
	"github.com/owncast/owncast/persistence/configrepository"
)

// fakeFloodTimeoutConfig overrides only GetChatFloodTimeoutDurationSeconds;
// every other ConfigRepository method is inherited from the embedded (nil)
// interface and is never called by startChatRejectionTimeout.
type fakeFloodTimeoutConfig struct {
	configrepository.ConfigRepository
	seconds float64
}

func (f fakeFloodTimeoutConfig) GetChatFloodTimeoutDurationSeconds() float64 { return f.seconds }

// waitForInTimeoutFalse polls c.inTimeout until it clears or the deadline
// passes, returning whether it cleared in time.
func waitForInTimeoutFalse(c *Client, timeout time.Duration) bool {
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if !c.inTimeout {
			return true
		}
		time.Sleep(10 * time.Millisecond)
	}
	return !c.inTimeout
}

// TestABCheckFloodTimeoutUsesConfiguredDuration verifies that a moderator-
// configured flood/spam rejection timeout (instead of the old hardcoded 10
// seconds) is actually used when a client trips the rate limiter.
func TestABCheckFloodTimeoutUsesConfiguredDuration(t *testing.T) {
	client := &Client{
		User:   &models.User{ID: "u1", DisplayName: "Tester"},
		server: &Service{configRepository: fakeFloodTimeoutConfig{seconds: 0.05}},
	}

	client.startChatRejectionTimeout()

	if !client.inTimeout {
		t.Fatal("expected client to be in timeout immediately after tripping the flood limiter")
	}

	if !waitForInTimeoutFalse(client, 2*time.Second) {
		t.Fatal("expected the configured (short) flood timeout to expire well before the old hardcoded 10s default")
	}
}

// TestABCheckFloodTimeoutNonPositiveConfigFallsBackToDefault verifies that a
// misconfigured (zero or negative) timeout duration does not disable
// flood protection outright; it must fall back to a sensible default
// instead of expiring (almost) immediately.
func TestABCheckFloodTimeoutNonPositiveConfigFallsBackToDefault(t *testing.T) {
	for _, seconds := range []float64{0, -5} {
		client := &Client{
			User:   &models.User{ID: "u2", DisplayName: "Tester"},
			server: &Service{configRepository: fakeFloodTimeoutConfig{seconds: seconds}},
		}

		client.startChatRejectionTimeout()

		if !client.inTimeout {
			t.Fatalf("seconds=%v: expected client to be in timeout immediately after tripping the flood limiter", seconds)
		}

		time.Sleep(300 * time.Millisecond)

		if !client.inTimeout {
			t.Fatalf("seconds=%v: a misconfigured flood timeout must fall back to a sensible default, not disable the timeout", seconds)
		}
	}
}
