package autostart

import "testing"

// TestEnabledIsReadOnly checks the OS lookup path without changing anything.
func TestEnabledIsReadOnly(t *testing.T) {
	if !Supported() {
		t.Skip("auto launch not supported on this platform")
	}
	if _, err := Enabled(); err != nil {
		t.Fatalf("Enabled: %v", err)
	}
	if _, err := exePath(); err != nil {
		t.Fatalf("exePath: %v", err)
	}
	if err := Sync(); err != nil {
		t.Fatalf("Sync: %v", err)
	}
}
