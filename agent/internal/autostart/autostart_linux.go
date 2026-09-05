//go:build !windows && !darwin

package autostart

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

const desktopFileName = "prism-agent.desktop"

func Supported() bool { return true }

func Enabled() (bool, error) {
	path, err := desktopPath()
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

func SetEnabled(on bool) error {
	path, err := desktopPath()
	if err != nil {
		return err
	}
	if !on {
		if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
			return err
		}
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	body, err := desktopBody()
	if err != nil {
		return err
	}
	return os.WriteFile(path, []byte(body), 0o644)
}

func Sync() error {
	enabled, err := Enabled()
	if err != nil || !enabled {
		return err
	}
	path, err := desktopPath()
	if err != nil {
		return err
	}
	existing, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	body, err := desktopBody()
	if err != nil {
		return err
	}
	if strings.TrimSpace(string(existing)) == strings.TrimSpace(body) {
		return nil
	}
	return SetEnabled(true)
}

func desktopPath() (string, error) {
	dir := os.Getenv("XDG_CONFIG_HOME")
	if dir == "" {
		home, err := os.UserHomeDir()
		if err != nil {
			return "", err
		}
		dir = filepath.Join(home, ".config")
	}
	return filepath.Join(dir, "autostart", desktopFileName), nil
}

func desktopBody() (string, error) {
	exe, err := exePath()
	if err != nil {
		return "", err
	}
	return fmt.Sprintf(`[Desktop Entry]
Type=Application
Name=Prism Agent
Comment=Local code intelligence agent for Prism
Exec="%s" %s
Terminal=false
X-GNOME-Autostart-enabled=true
`, exe, StartupFlag), nil
}
