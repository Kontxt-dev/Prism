// Package config manages Bridge CLI configuration stored on disk.
// Config file location: ~/.config/prism/bridge.json  (XDG)
//
// Fields:
//   - APIBaseURL: e.g. "https://api.prism.app"  (or http://localhost:8000 for dev)
//   - DeviceToken: long-lived token received after pairing
//   - MachineName: display name for this device
package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
)

const configFileName = "bridge.json"

// Config holds all persisted Bridge configuration.
type Config struct {
	APIBaseURL  string `json:"api_base_url"`
	DeviceToken string `json:"device_token"`
	MachineName string `json:"machine_name"`
}

// configDir returns the OS-appropriate config directory.
func configDir() (string, error) {
	switch runtime.GOOS {
	case "windows":
		base := os.Getenv("APPDATA")
		if base == "" {
			return "", errors.New("APPDATA not set")
		}
		return filepath.Join(base, "Prism"), nil
	case "darwin":
		home, err := os.UserHomeDir()
		if err != nil {
			return "", err
		}
		return filepath.Join(home, ".config", "prism"), nil
	default: // Linux / WSL
		xdg := os.Getenv("XDG_CONFIG_HOME")
		if xdg == "" {
			home, err := os.UserHomeDir()
			if err != nil {
				return "", err
			}
			xdg = filepath.Join(home, ".config")
		}
		return filepath.Join(xdg, "prism"), nil
	}
}

// ConfigPath returns the full path to the config file.
func ConfigPath() (string, error) {
	dir, err := configDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, configFileName), nil
}

// Load reads the config from disk. Returns a zero-value Config if not found.
func Load() (*Config, error) {
	path, err := ConfigPath()
	if err != nil {
		return &Config{}, err
	}
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return &Config{}, nil
	}
	if err != nil {
		return &Config{}, fmt.Errorf("reading config: %w", err)
	}
	var cfg Config
	if err := json.Unmarshal(data, &cfg); err != nil {
		return &Config{}, fmt.Errorf("parsing config: %w", err)
	}
	return &cfg, nil
}

// Save writes the config to disk, creating parent dirs as needed.
func (c *Config) Save() error {
	path, err := ConfigPath()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return fmt.Errorf("creating config dir: %w", err)
	}
	data, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return fmt.Errorf("serialising config: %w", err)
	}
	return os.WriteFile(path, data, 0o600)
}

// IsLoggedIn reports whether a device token is stored.
func (c *Config) IsLoggedIn() bool {
	return c.DeviceToken != ""
}

// APIBase returns the API base URL, defaulting to the production URL.
func (c *Config) APIBase() string {
	if c.APIBaseURL != "" {
		return c.APIBaseURL
	}
	return "https://api.prism.app"
}
