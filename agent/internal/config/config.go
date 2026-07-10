package config

import (
	"fmt"
	"os"
	"strings"
)

type Config struct {
	APIURL      string
	DeviceToken string
	ProjectID   string
	RootPath    string
	Watch       bool
}

func Load() (Config, error) {
	cfg := Config{
		APIURL:      strings.TrimRight(getEnv("PRISM_API_URL", "http://localhost:8000"), "/"),
		DeviceToken: os.Getenv("PRISM_DEVICE_TOKEN"),
		ProjectID:   os.Getenv("PRISM_PROJECT_ID"),
		RootPath:    os.Getenv("PRISM_ROOT_PATH"),
		Watch:       getEnv("PRISM_WATCH", "true") == "true",
	}

	if cfg.DeviceToken == "" {
		return cfg, fmt.Errorf("PRISM_DEVICE_TOKEN is required")
	}
	if cfg.ProjectID == "" {
		return cfg, fmt.Errorf("PRISM_PROJECT_ID is required")
	}
	if cfg.RootPath == "" {
		return cfg, fmt.Errorf("PRISM_ROOT_PATH is required")
	}
	return cfg, nil
}

func getEnv(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}
