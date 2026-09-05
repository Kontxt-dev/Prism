//go:build windows

package autostart

import (
	"errors"
	"strings"

	"golang.org/x/sys/windows/registry"
)

const (
	runKeyPath = `Software\Microsoft\Windows\CurrentVersion\Run`
	valueName  = "PrismAgent"
)

// Supported reports whether launch-at-login can be toggled on this platform.
func Supported() bool { return true }

// Enabled reports whether the agent is registered to launch at login.
func Enabled() (bool, error) {
	value, err := currentCommand()
	if err != nil {
		return false, err
	}
	return value != "", nil
}

// SetEnabled registers or unregisters the running binary for launch at login.
func SetEnabled(on bool) error {
	if !on {
		key, err := registry.OpenKey(registry.CURRENT_USER, runKeyPath, registry.SET_VALUE)
		if err != nil {
			if errors.Is(err, registry.ErrNotExist) {
				return nil
			}
			return err
		}
		defer key.Close()
		if err := key.DeleteValue(valueName); err != nil && !errors.Is(err, registry.ErrNotExist) {
			return err
		}
		return nil
	}

	command, err := startupCommand()
	if err != nil {
		return err
	}
	key, _, err := registry.CreateKey(registry.CURRENT_USER, runKeyPath, registry.SET_VALUE)
	if err != nil {
		return err
	}
	defer key.Close()
	return key.SetStringValue(valueName, command)
}

// Sync rewrites the startup entry when it points at a stale path — for example
// after the user moved or reinstalled the binary. It is a no-op when auto
// launch is off.
func Sync() error {
	current, err := currentCommand()
	if err != nil || current == "" {
		return err
	}
	want, err := startupCommand()
	if err != nil {
		return err
	}
	if strings.EqualFold(current, want) {
		return nil
	}
	return SetEnabled(true)
}

func currentCommand() (string, error) {
	key, err := registry.OpenKey(registry.CURRENT_USER, runKeyPath, registry.QUERY_VALUE)
	if err != nil {
		if errors.Is(err, registry.ErrNotExist) {
			return "", nil
		}
		return "", err
	}
	defer key.Close()
	value, _, err := key.GetStringValue(valueName)
	if err != nil {
		if errors.Is(err, registry.ErrNotExist) {
			return "", nil
		}
		return "", err
	}
	return strings.TrimSpace(value), nil
}

func startupCommand() (string, error) {
	exe, err := exePath()
	if err != nil {
		return "", err
	}
	return `"` + exe + `" ` + StartupFlag, nil
}
