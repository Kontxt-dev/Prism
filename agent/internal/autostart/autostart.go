package autostart

import (
	"os"
	"path/filepath"
)

const StartupFlag = "--startup"

func LaunchedAtStartup() bool {
	return IsStartupArgs(os.Args[1:])
}

func IsStartupArgs(args []string) bool {
	for _, arg := range args {
		if arg == StartupFlag {
			return true
		}
	}
	return false
}

func exePath() (string, error) {
	exe, err := os.Executable()
	if err != nil {
		return "", err
	}
	if resolved, err := filepath.EvalSymlinks(exe); err == nil {
		exe = resolved
	}
	return filepath.Abs(exe)
}
