package store

import (
	"encoding/json"
	"os"
	"path/filepath"
)

type Config struct {
	APIURL          string   `json:"api_url"`
	DeviceToken     string   `json:"device_token"`
	DeviceID        string   `json:"device_id"`
	ProjectID       string   `json:"project_id,omitempty"`
	RootPath        string   `json:"root_path,omitempty"`
	ManualRepos     []string `json:"manual_repos,omitempty"`
	RunInBackground bool     `json:"run_in_background,omitempty"`
}

func configPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	dir := filepath.Join(home, ".prism")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, "agent-config.json"), nil
}

func LoadConfig() (Config, error) {
	path, err := configPath()
	if err != nil {
		return Config{}, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return Config{APIURL: "http://localhost:8000"}, nil
		}
		return Config{}, err
	}
	var cfg Config
	if err := json.Unmarshal(data, &cfg); err != nil {
		return Config{}, err
	}
	if cfg.APIURL == "" {
		cfg.APIURL = "http://localhost:8000"
	}
	return cfg, nil
}

func SaveConfig(cfg Config) error {
	path, err := configPath()
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

func ClearConfig() error {
	path, err := configPath()
	if err != nil {
		return err
	}
	return os.Remove(path)
}
