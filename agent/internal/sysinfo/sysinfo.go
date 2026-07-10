package sysinfo

import (
	"os"
	"os/user"
	"runtime"
)

type Info struct {
	OS           string `json:"os"`
	Arch         string `json:"arch"`
	Hostname     string `json:"hostname"`
	Username     string `json:"username"`
	CPUs         int    `json:"cpus"`
	AgentVersion string `json:"agent_version"`
	HomeDir      string `json:"home_dir"`
}

func Collect(version string) Info {
	hostname, _ := os.Hostname()
	username := ""
	if u, err := user.Current(); err == nil {
		username = u.Username
	}
	home, _ := os.UserHomeDir()
	return Info{
		OS:           runtime.GOOS,
		Arch:         runtime.GOARCH,
		Hostname:     hostname,
		Username:     username,
		CPUs:         runtime.NumCPU(),
		AgentVersion: version,
		HomeDir:      home,
	}
}
