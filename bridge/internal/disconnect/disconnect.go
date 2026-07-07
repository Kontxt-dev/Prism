// Package disconnect clears local Bridge state and stops background processes.
package disconnect

import (
	"fmt"
	"os"
	"os/exec"
	"runtime"

	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/launchd"
	"github.com/prism-app/prism-bridge/internal/mcp"
)

// Local clears saved credentials, MCP config, Cursor hooks, and auto-start.
func Local() error {
	cfg, _ := config.Load()
	if cfg != nil {
		cfg.DeviceToken = ""
		_ = cfg.Save()
	}
	_ = mcp.RemoveGlobal()
	_ = hooks.Uninstall()
	_ = launchd.Uninstall()
	return nil
}

// Full performs Local cleanup and stops the background daemon.
func Full() error {
	if err := Local(); err != nil {
		return err
	}
	if err := stopDaemon(); err != nil {
		return fmt.Errorf("stop daemon: %w", err)
	}
	return nil
}

func stopDaemon() error {
	switch runtime.GOOS {
	case "windows":
		// Only kill daemon processes — not "disconnect" / "manage" invocations.
		script := `Get-CimInstance Win32_Process -Filter "Name='prism-bridge.exe'" ` +
			`| Where-Object { $_.CommandLine -match '\sdaemon(\s|$)' } ` +
			`| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }`
		cmd := exec.Command("powershell", "-NoProfile", "-NonInteractive", "-Command", script)
		if out, err := cmd.CombinedOutput(); err != nil {
			return fmt.Errorf("%w: %s", err, string(out))
		}
		return nil
	default:
		_ = exec.Command("pkill", "-f", "prism-bridge.*daemon").Run()
		return nil
	}
}

// IsDaemonRunning reports whether the local pair server appears to be up.
func IsDaemonRunning(check func() bool) bool {
	if check != nil {
		return check()
	}
	return false
}

// InstalledBinary returns the path to the installed bridge binary, if present.
func InstalledBinary() (string, bool) {
	name := "prism-bridge"
	if runtime.GOOS == "windows" {
		name = "prism-bridge.exe"
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "", false
	}
	path := fmt.Sprintf("%s/.prism/bin/%s", home, name)
	if _, err := os.Stat(path); err != nil {
		return "", false
	}
	return path, true
}
