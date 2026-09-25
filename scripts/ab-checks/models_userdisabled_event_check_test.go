package models

import "testing"

// TestABCheckUserDisabledIsAValidWebhookEvent verifies that the new
// user-disabled (forced disconnect) event type is one that a webhook
// subscriber is actually allowed to register for.
func TestABCheckUserDisabledIsAValidWebhookEvent(t *testing.T) {
	if !HasValidEvents([]EventType{UserDisabled}) {
		t.Fatal("expected models.UserDisabled to be accepted as a valid, subscribable webhook event type")
	}
}
