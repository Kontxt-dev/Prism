package main

import (
	"fmt"
	"os"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/config"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		fmt.Fprintf(os.Stderr, "config error: %v\n", err)
		os.Exit(1)
	}
	rt := agent.New(agent.Config{
		APIURL: cfg.APIURL, DeviceToken: cfg.DeviceToken,
		ProjectID: cfg.ProjectID, RootPath: cfg.RootPath, Watch: cfg.Watch,
	})
	if err := rt.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "agent error: %v\n", err)
		os.Exit(1)
	}
}
