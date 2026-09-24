package rtmp

import "testing"

// TestABCheckSecretMatchRejectsEmptyKey verifies that secretMatch never
// grants access when the configured stream key is empty, while leaving
// normal matching behavior intact.
func TestABCheckSecretMatchRejectsEmptyKey(t *testing.T) {
	cases := []struct {
		name          string
		configuredKey string
		path          string
		want          bool
	}{
		{"empty configured key with empty path suffix must not match", "", "/live/", false},
		{"empty configured key with nonempty path suffix must not match", "", "/live/abc", false},
		{"empty configured key with no suffix at all must not match", "", "/live", false},
		{"regression: normal matching key still works", "abc123", "/live/abc123", true},
		{"regression: mismatched key still rejected", "abc123", "/live/wrong", false},
	}

	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := secretMatch(c.configuredKey, c.path); got != c.want {
				t.Errorf("secretMatch(%q, %q) = %v, want %v", c.configuredKey, c.path, got, c.want)
			}
		})
	}
}
