package logging

import (
	"fmt"
	"log"
	"os"
	"path/filepath"
	"time"
)

// HookLogPath returns the dedicated Cursor hook activity log.
func HookLogPath() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return filepath.Join(home, ".prism", "logs", "cursor-hooks.log")
}

// ResetLogsForInstall archives old bridge + hook logs and starts fresh files.
// Call on `prism-bridge install` and when a new binary replaces the old one.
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
	for _, name := range []string{"prism-bridge.log", "cursor-hooks.log"} {
		path := filepath.Join(dir, name)
		if _, statErr := os.Stat(path); statErr == nil {
			archive := filepath.Join(dir, fmt.Sprintf("%s.%s.bak", name, stamp))
			_ = os.Rename(path, archive)
		}
		// Drop rotated fragments from previous installs
		for i := 1; i <= defaultMaxFiles; i++ {
			rotated := fmt.Sprintf("%s.%d", path, i)
			_ = os.Remove(rotated)
		}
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
	hookLog := HookLogPath()
	return os.WriteFile(hookLog, []byte(banner), 0o644)
}

// AppendHookLog writes a line to cursor-hooks.log (used by hook scripts via path in installer).
func AppendHookLog(line string) {
	path := HookLogPath()
	if path == "" {
		return
	}
	_ = os.MkdirAll(filepath.Dir(path), 0o755)
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer f.Close()
	ts := time.Now().UTC().Format("2006-01-02 15:04:05")
	_, _ = fmt.Fprintf(f, "%s %s\n", ts, line)
}

// LogSessionStart writes a clear daemon session banner.
func LogSessionStart(version, logPath string) {
	log.Printf("=== session start bridge=%s log=%s ===", version, logPath)
}
