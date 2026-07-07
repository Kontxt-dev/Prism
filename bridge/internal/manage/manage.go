package manage

import (
	_ "embed"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"

	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/disconnect"
	"github.com/prism-app/prism-bridge/internal/localserver"
)

//go:embed assets/prism-manager.ps1
var windowsManagerPS1 []byte

//go:embed assets/pick-workspace.ps1
var windowsPickWorkspacePS1 []byte

const managerScriptName = "prism-manager.ps1"
const pickWorkspaceScriptName = "pick-workspace.ps1"

// InstallAssets copies bundled manager scripts next to the installed binary.
func InstallAssets(binDir string) error {
	if runtime.GOOS != "windows" {
		return nil
	}
	if err := os.WriteFile(filepath.Join(binDir, managerScriptName), windowsManagerPS1, 0o644); err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(binDir, pickWorkspaceScriptName), windowsPickWorkspacePS1, 0o644)
}

// ManagerScriptPath returns the path to the Windows manager PowerShell script.
func ManagerScriptPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".prism", "bin", managerScriptName), nil
}

func PickWorkspaceScriptPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".prism", "bin", pickWorkspaceScriptName), nil
}

// LaunchPickWorkspace opens the Windows folder picker and syncs the selection to Prism.
func LaunchPickWorkspace() error {
	script, err := PickWorkspaceScriptPath()
	if err != nil {
		return err
	}
	if _, err := os.Stat(script); err != nil {
		if path, ok := disconnect.InstalledBinary(); ok {
			if installErr := InstallAssets(filepath.Dir(path)); installErr != nil {
				return installErr
			}
		}
	}
	if _, err := os.Stat(script); err != nil {
		return fmt.Errorf("pick-workspace script not found — run install first")
	}
	cmd := exec.Command(
		"powershell.exe",
		"-NoProfile",
		"-ExecutionPolicy", "Bypass",
		"-STA",
		"-File", script,
	)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd.Run()
}

// Launch opens the platform-appropriate Bridge manager UI.
func Launch() error {
	switch runtime.GOOS {
	case "windows":
		return launchWindows()
	case "darwin":
		return launchDarwin()
	default:
		return launchLinux()
	}
}

func launchWindows() error {
	script, err := ManagerScriptPath()
	if err != nil {
		return err
	}
	if _, err := os.Stat(script); err != nil {
		if path, ok := disconnect.InstalledBinary(); ok {
			if installErr := InstallAssets(filepath.Dir(path)); installErr != nil {
				return installErr
			}
		}
	}
	if _, err := os.Stat(script); err != nil {
		return fmt.Errorf("manager script not found — run install first")
	}
	cmd := exec.Command(
		"powershell.exe",
		"-NoProfile",
		"-ExecutionPolicy", "Bypass",
		"-STA",
		"-File", script,
	)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	return cmd.Start()
}

func launchDarwin() error {
	bin, ok := disconnect.InstalledBinary()
	if !ok {
		bin = "prism-bridge"
	}
	daemon := onOff(localserver.IsRunning(localserver.DefaultPort))
	account := "not connected"
	if cfg, err := config.Load(); err == nil && cfg.IsLoggedIn() {
		account = "connected (" + cfg.MachineName + ")"
	}

	script := fmt.Sprintf(
		`display dialog "Prism Bridge Manager`+"\n\n"+`Daemon: %s`+"\n"+`Account: %s`+"\n\n"+`Disconnect stops the local bridge and removes Prism from Cursor MCP." buttons {"Close", "Disconnect"} default button "Close" with title "Prism Bridge"`,
		daemon, account,
	)
	out, err := exec.Command("osascript", "-e", script).Output()
	if err != nil {
		return err
	}
	if string(out) == "Disconnect\n" {
		cmd := exec.Command(bin, "disconnect")
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		return cmd.Run()
	}
	return nil
}

func launchLinux() error {
	bin, ok := disconnect.InstalledBinary()
	if !ok {
		return fmt.Errorf("bridge not installed — use Connect in the Prism web app")
	}
	daemon := onOff(localserver.IsRunning(localserver.DefaultPort))
	account := "not connected"
	if cfg, err := config.Load(); err == nil && cfg.IsLoggedIn() {
		account = "connected (" + cfg.MachineName + ")"
	}
	fmt.Printf("Prism Bridge Manager\n\nDaemon: %s\nAccount: %s\n\n", daemon, account)
	fmt.Println("  [1] Disconnect")
	fmt.Println("  [2] Close")
	fmt.Print("Choice: ")
	var choice string
	_, _ = fmt.Scanln(&choice)
	if choice == "1" {
		cmd := exec.Command(bin, "disconnect")
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		return cmd.Run()
	}
	return nil
}

func onOff(v bool) string {
	if v {
		return "running"
	}
	return "stopped"
}
