//go:build !windows && !darwin

package hotkey

// StartCtrlAltP is a no-op on platforms without a global hotkey implementation yet.
// The agent UI toggle still works.
func StartCtrlAltP(onTrigger func()) error {
	return nil
}

func Stop() {}
