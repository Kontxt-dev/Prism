//go:build !darwin && !windows

package picker

import (
	"context"
	"fmt"
	"os/exec"
	"strings"
)

func pickFolderPlatform(ctx context.Context) (string, bool, error) {
	if _, err := exec.LookPath("zenity"); err == nil {
		out, runErr := exec.CommandContext(
			ctx,
			"zenity",
			"--file-selection",
			"--directory",
			"--title=Select your Cursor project folder",
		).Output()
		if runErr != nil {
			if strings.Contains(runErr.Error(), "cancelled") {
				return "", true, nil
			}
			return "", false, runErr
		}
		path := strings.TrimSpace(string(out))
		if path == "" {
			return "", true, nil
		}
		return path, false, nil
	}
	return "", false, fmt.Errorf("folder picker not available — use sync-workspace --path")
}
