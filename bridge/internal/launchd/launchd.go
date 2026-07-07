// Package launchd installs/removes a macOS launchd plist so the Bridge daemon
// starts automatically on login.  No-ops on non-darwin platforms.
package launchd

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"text/template"
)

const plistID = "app.prism.bridge"

var plistTemplate = template.Must(template.New("plist").Parse(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{{.Label}}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{{.Exe}}</string>
        <string>daemon</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
    </dict>
    <key>StandardOutPath</key>
    <string>{{.LogDir}}/prism-bridge.log</string>
    <key>StandardErrorPath</key>
    <string>{{.LogDir}}/prism-bridge-error.log</string>
    <key>ThrottleInterval</key>
    <integer>10</integer>
</dict>
</plist>
`))

type plistData struct {
	Label  string
	Exe    string
	LogDir string
}

// Install registers the Bridge daemon with launchd.
// exe is the path to the prism-bridge binary (os.Executable() from the caller).
func Install(exe string) error {
	if runtime.GOOS != "darwin" {
		return nil // only macOS for now
	}

	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}

	logDir := filepath.Join(home, "Library", "Logs", "Prism")
	if err := os.MkdirAll(logDir, 0o755); err != nil {
		return fmt.Errorf("mkdir logs: %w", err)
	}

	plistDir := filepath.Join(home, "Library", "LaunchAgents")
	if err := os.MkdirAll(plistDir, 0o755); err != nil {
		return fmt.Errorf("mkdir LaunchAgents: %w", err)
	}

	plistPath := filepath.Join(plistDir, plistID+".plist")

	f, err := os.Create(plistPath)
	if err != nil {
		return fmt.Errorf("create plist: %w", err)
	}
	defer f.Close()

	if err := plistTemplate.Execute(f, plistData{
		Label:  plistID,
		Exe:    exe,
		LogDir: logDir,
	}); err != nil {
		return fmt.Errorf("render plist: %w", err)
	}

	// Unload (ignore error if not loaded) then load
	_ = exec.Command("launchctl", "unload", plistPath).Run()
	if err := exec.Command("launchctl", "load", plistPath).Run(); err != nil {
		return fmt.Errorf("launchctl load: %w", err)
	}

	fmt.Printf("✓ Launchd service installed: %s\n", plistPath)
	fmt.Println("  Bridge will auto-start on login.")
	return nil
}

// Uninstall removes the launchd service.
func Uninstall() error {
	if runtime.GOOS != "darwin" {
		return nil
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	plistPath := filepath.Join(home, "Library", "LaunchAgents", plistID+".plist")
	_ = exec.Command("launchctl", "unload", plistPath).Run()
	_ = os.Remove(plistPath)
	return nil
}

// IsInstalled returns true if the plist file exists on disk.
func IsInstalled() bool {
	if runtime.GOOS != "darwin" {
		return false
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return false
	}
	_, err = os.Stat(filepath.Join(home, "Library", "LaunchAgents", plistID+".plist"))
	return err == nil
}
