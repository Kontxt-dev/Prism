package main

import (
	"flag"
	"fmt"
	"os"
	"strings"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/config"
	"github.com/prism-app/prism-agent/internal/contextbridge"
)

func main() {
	if len(os.Args) >= 2 && os.Args[1] == "context" {
		runContext(os.Args[2:])
		return
	}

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

func runContext(args []string) {
	fs := flag.NewFlagSet("context", flag.ContinueOnError)
	fs.SetOutput(os.Stderr)
	query := fs.String("query", "", "user query")
	projectID := fs.String("project-id", "", "optional project id")
	provider := fs.String("provider", "claude-code", "provider tag")
	if err := fs.Parse(args); err != nil {
		os.Exit(0) // fail open for hooks
	}
	q := strings.TrimSpace(*query)
	if q == "" && fs.NArg() > 0 {
		q = strings.TrimSpace(strings.Join(fs.Args(), " "))
	}
	// Fail open: never non-zero for hook usage.
	text, _ := contextbridge.FetchFormattedPrompt(q, *projectID, *provider)
	if text != "" {
		fmt.Fprint(os.Stdout, text)
	}
	os.Exit(0)
}
