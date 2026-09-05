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

func Supported() bool { return true }

func Enabled() (bool, error) {
	value, err := currentCommand()
	if err != nil {
		return false, err
	}
	return value != "", nil
}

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
