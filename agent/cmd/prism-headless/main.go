// prism-headless is a minimal CLI wrapper around agent.Runtime for
// environments without the Wails desktop app (e.g. WSL/CI). It supports the
// one operation the desktop app's UI otherwise provides: pairing a device
// with a code from Prism's Connections page. Once paired, it runs the same
// heartbeat/discovery/index daemon the desktop app runs in the background.
package main

import (
	"fmt"
	"os"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/claudecode"
)

func usage() {
	fmt.Fprintln(os.Stderr, "usage: prism-headless pair <code>")
	fmt.Fprintln(os.Stderr, "       prism-headless claudecode-pair <api-base> <code>")
	fmt.Fprintln(os.Stderr, "       prism-headless claudecode-enable")
	fmt.Fprintln(os.Stderr, "       prism-headless claudecode-disable")
	fmt.Fprintln(os.Stderr, "       prism-headless claudecode-status")
	os.Exit(2)
}

func main() {
	if len(os.Args) < 2 {
		usage()
	}

	switch os.Args[1] {
	case "pair":
		if len(os.Args) < 3 {
			usage()
		}
		rt := agent.NewRuntime()
		deviceID, err := rt.Pair(os.Args[2])
		if err != nil {
			fmt.Fprintln(os.Stderr, "pair failed:", err)
			os.Exit(1)
		}
		fmt.Println("PAIRED device_id=" + deviceID)
		select {} // Pair() already started the daemon goroutines; keep the process alive.

	case "claudecode-pair":
		if len(os.Args) < 4 {
			usage()
		}
		if err := claudecode.Pair(os.Args[2], os.Args[3]); err != nil {
			fmt.Fprintln(os.Stderr, "claudecode pair failed:", err)
			os.Exit(1)
		}
		fmt.Println("CLAUDECODE_PAIRED")

	case "claudecode-enable":
		if err := claudecode.Enable(); err != nil {
			fmt.Fprintln(os.Stderr, "claudecode enable failed:", err)
			os.Exit(1)
		}
		scriptPath, _ := claudecode.ScriptPath()
		fmt.Println("CLAUDECODE_ENABLED script=" + scriptPath)

	case "claudecode-disable":
		if err := claudecode.Disable(); err != nil {
			fmt.Fprintln(os.Stderr, "claudecode disable failed:", err)
			os.Exit(1)
		}
		fmt.Println("CLAUDECODE_DISABLED")

	case "claudecode-status":
		fmt.Printf("paired=%v enabled=%v\n", claudecode.IsPaired(), claudecode.IsInstalled())

	default:
		usage()
	}
}
