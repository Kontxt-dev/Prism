// Package autostart registers Prism Agent with the OS so it launches when the
// user signs in. Each platform has its own mechanism (registry Run key on
// Windows, a LaunchAgent on macOS, an XDG .desktop entry on Linux).
package autostart

import (
	"os"
	"path/filepath"
)

// StartupFlag is passed to the agent when the OS launches it at login, so the
// window can come up minimised instead of stealing focus.
const StartupFlag = "--startup"

// LaunchedAtStartup reports whether this process was started by the OS login
// hook rather than by the user.
func LaunchedAtStartup() bool {
	for _, arg := range os.Args[1:] {
		if arg == StartupFlag {
			return true
		}
	}
	return false
}

// exePath returns the absolute, symlink-free path of the running binary.
func exePath() (string, error) {
	exe, err := os.Executable()
	if err != nil {
		return "", err
	}
	if resolved, err := filepath.EvalSymlinks(exe); err == nil {
		exe = resolved
	}
	return filepath.Abs(exe)
}
