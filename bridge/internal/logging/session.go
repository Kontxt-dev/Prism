package logging

import (
	"fmt"
	"log"
	"os"
	"path/filepath"
	"time"
)

// ResetLogsForInstall archives old bridge logs and starts a fresh file.
func ResetLogsForInstall(version string) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	dir := filepath.Join(home, ".prism", "logs")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}

	stamp := time.Now().UTC().Format("20060102-150405")
	name := "prism-bridge.log"
	path := filepath.Join(dir, name)
	if _, statErr := os.Stat(path); statErr == nil {
		archive := filepath.Join(dir, fmt.Sprintf("%s.%s.bak", name, stamp))
		_ = os.Rename(path, archive)
	}
	for i := 1; i <= defaultMaxFiles; i++ {
		rotated := fmt.Sprintf("%s.%d", path, i)
		_ = os.Remove(rotated)
	}

	banner := fmt.Sprintf(
		"=== Prism Bridge %s installed %s ===\n",
		version,
		time.Now().UTC().Format(time.RFC3339),
	)
	bridgeLog := filepath.Join(dir, "prism-bridge.log")
	if err := os.WriteFile(bridgeLog, []byte(banner), 0o644); err != nil {
		return err
	}
	return nil
}

// LogSessionStart writes a clear daemon session banner.
func LogSessionStart(version, logPath string) {
	log.Printf("=== session start bridge=%s log=%s ===", version, logPath)
}
