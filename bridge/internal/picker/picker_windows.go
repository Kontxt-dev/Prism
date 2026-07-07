//go:build windows

package picker

import (
	"context"
	"os/exec"
	"strings"
)

func pickFolderPlatform(ctx context.Context) (string, bool, error) {
	script := `
Add-Type -AssemblyName System.Windows.Forms
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Select the project folder you have open in Cursor'
$d.UseDescriptionForTitle = $true
if ($d.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { exit 2 }
[Console]::Out.Write($d.SelectedPath)
`
	cmd := exec.CommandContext(ctx, "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-Command", script)
	out, err := cmd.Output()
	if err != nil {
		if exit, ok := err.(*exec.ExitError); ok && exit.ExitCode() == 2 {
			return "", true, nil
		}
		return "", false, err
	}
	path := strings.TrimSpace(string(out))
	if path == "" {
		return "", true, nil
	}
	return path, false, nil
}
