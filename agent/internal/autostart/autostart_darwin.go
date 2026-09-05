//go:build darwin

package autostart

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

const launchAgentLabel = "app.prism.agent"

// Supported reports whether launch-at-login can be toggled on this platform.
func Supported() bool { return true }

// Enabled reports whether the agent is registered to launch at login.
func Enabled() (bool, error) {
	path, err := plistPath()
	if err != nil {
		return false, err
	}
	if _, err := os.Stat(path); err != nil {
		if os.IsNotExist(err) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

// SetEnabled writes or removes the LaunchAgent plist for the running binary.
func SetEnabled(on bool) error {
	path, err := plistPath()
	if err != nil {
		return err
	}
	if !on {
		_ = exec.Command("launchctl", "unload", path).Run()
		if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
			return err
		}
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	body, err := plistBody()
	if err != nil {
		return err
	}
	if err := os.WriteFile(path, []byte(body), 0o644); err != nil {
		return err
	}
	// Best effort: registers it for this session too, not just the next login.
	_ = exec.Command("launchctl", "load", path).Run()
	return nil
}

// Sync rewrites the LaunchAgent when it points at a stale binary path.
func Sync() error {
	enabled, err := Enabled()
	if err != nil || !enabled {
		return err
	}
	path, err := plistPath()
	if err != nil {
		return err
	}
	existing, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	body, err := plistBody()
	if err != nil {
		return err
	}
	if strings.TrimSpace(string(existing)) == strings.TrimSpace(body) {
		return nil
	}
	return SetEnabled(true)
}

func plistPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, "Library", "LaunchAgents", launchAgentLabel+".plist"), nil
}

func plistBody() (string, error) {
	exe, err := exePath()
	if err != nil {
		return "", err
	}
	return fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>%s</string>
	<key>ProgramArguments</key>
	<array>
		<string>%s</string>
		<string>%s</string>
	</array>
	<key>RunAtLoad</key>
	<true/>
</dict>
</plist>
`, launchAgentLabel, exe, StartupFlag), nil
}
