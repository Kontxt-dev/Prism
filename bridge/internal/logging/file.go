// Package logging configures bridge log output for background daemons.
package logging

import (
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
)

// SetupFileLogging writes daemon logs under ~/.prism/logs/ with rotation.
// Callers in foreground terminals are unaffected — we tee to both stdout and file.
func SetupFileLogging() (closeFn func(), logPath string, err error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return nil, "", err
	}
	dir := filepath.Join(home, ".prism", "logs")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, "", fmt.Errorf("mkdir logs: %w", err)
	}
	path := filepath.Join(dir, "prism-bridge.log")
	w, err := NewRotatingWriter(path, defaultMaxBytes, defaultMaxFiles)
	if err != nil {
		return nil, "", err
	}

	log.SetOutput(io.MultiWriter(os.Stdout, w))
	log.SetFlags(log.LstdFlags | log.Lmsgprefix)
	log.SetPrefix("prism-bridge ")

	return func() { _ = w.Close() }, path, nil
}

// DefaultLogPath returns the expected log file location.
func DefaultLogPath() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return filepath.Join(home, ".prism", "logs", "prism-bridge.log")
}
