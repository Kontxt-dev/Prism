// Package launchd installs Bridge as an OS background service (launchd / schtasks).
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
const windowsTaskName = "Prism Bridge"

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

// Install registers the Bridge daemon to auto-start on login.
func Install(exe string) error {
	switch runtime.GOOS {
	case "darwin":
		return installDarwin(exe)
	case "windows":
		return installWindows(exe)
	default:
		return nil
	}
}

func installDarwin(exe string) error {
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

	_ = exec.Command("launchctl", "unload", plistPath).Run()
	if err := exec.Command("launchctl", "load", plistPath).Run(); err != nil {
		return fmt.Errorf("launchctl load: %w", err)
	}

	fmt.Printf("✓ Launchd service installed: %s\n", plistPath)
	fmt.Println("  Bridge will auto-start on login.")
	return nil
}

func installWindows(exe string) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	logDir := filepath.Join(home, ".prism", "logs")
	if err := os.MkdirAll(logDir, 0o755); err != nil {
		return fmt.Errorf("mkdir logs: %w", err)
	}

	// /TR must quote the executable path when it contains spaces.
	// Daemon itself also tees logs to ~/.prism/logs/prism-bridge.log.
	taskRun := fmt.Sprintf(`\"%s\" daemon`, exe)
	cmd := exec.Command(
		"schtasks",
		"/Create",
		"/TN", windowsTaskName,
		"/TR", taskRun,
		"/SC", "ONLOGON",
		"/RL", "LIMITED",
		"/F",
	)
	out, err := cmd.CombinedOutput()
	if err != nil {
		return fmt.Errorf("schtasks create: %w: %s", err, string(out))
	}
	fmt.Println("✓ Windows scheduled task installed (starts Bridge on login).")
	fmt.Printf("  Logs: %s\n", filepath.Join(logDir, "prism-bridge.log"))
	return nil
}

// Uninstall removes the OS service registration.
func Uninstall() error {
	switch runtime.GOOS {
	case "darwin":
		home, err := os.UserHomeDir()
		if err != nil {
			return err
		}
		plistPath := filepath.Join(home, "Library", "LaunchAgents", plistID+".plist")
		_ = exec.Command("launchctl", "unload", plistPath).Run()
		_ = os.Remove(plistPath)
		return nil
	case "windows":
		_ = exec.Command("schtasks", "/Delete", "/TN", windowsTaskName, "/F").Run()
		return nil
	default:
		return nil
	}
}

// IsInstalled returns true if an auto-start service is registered.
func IsInstalled() bool {
	switch runtime.GOOS {
	case "darwin":
		home, err := os.UserHomeDir()
		if err != nil {
			return false
		}
		_, err = os.Stat(filepath.Join(home, "Library", "LaunchAgents", plistID+".plist"))
		return err == nil
	case "windows":
		err := exec.Command("schtasks", "/Query", "/TN", windowsTaskName).Run()
		return err == nil
	default:
		return false
	}
}
