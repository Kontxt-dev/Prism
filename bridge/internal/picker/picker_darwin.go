//go:build darwin

package picker

import (
	"context"
	"os/exec"
	"strings"
)

func pickFolderPlatform(ctx context.Context) (string, bool, error) {
	script := `POSIX path of (choose folder with prompt "Select your Cursor project folder")`
	out, err := exec.CommandContext(ctx, "osascript", "-e", script).Output()
	if err != nil {
		if strings.Contains(err.Error(), "User canceled") || strings.Contains(string(out), "User canceled") {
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
