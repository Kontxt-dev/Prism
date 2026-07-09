// prism-bridge — connects Cursor to Prism (pair, daemon, MCP config).
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"syscall"
	"time"

	"github.com/spf13/cobra"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/daemon"
	"github.com/prism-app/prism-bridge/internal/disconnect"
	"github.com/prism-app/prism-bridge/internal/hooks"
	"github.com/prism-app/prism-bridge/internal/launchd"
	"github.com/prism-app/prism-bridge/internal/localserver"
	"github.com/prism-app/prism-bridge/internal/logging"
	"github.com/prism-app/prism-bridge/internal/manage"
	"github.com/prism-app/prism-bridge/internal/mcp"
	"github.com/prism-app/prism-bridge/internal/pair"
	"github.com/prism-app/prism-bridge/internal/watcher"
	"github.com/prism-app/prism-bridge/internal/workspace"
)

var version = "0.2.0"

func main() {
	rootCmd := &cobra.Command{
		Use:     "prism-bridge",
		Short:   "Prism Bridge — connects Cursor to Prism",
		Version: version,
	}

	rootCmd.AddCommand(
		daemonCmd(),
		openCmd(),
		loginCmd(),
		startCmd(),
		installCmd(),
		installHooksCmd(),
		installServiceCmd(),
		statusCmd(),
		logoutCmd(),
		disconnectCmd(),
		manageCmd(),
		syncWorkspaceCmd(),
		pickWorkspaceCmd(),
	)

	// Handle prism-bridge://pair?code=...&api=... when passed as sole arg
	if len(os.Args) == 2 {
		if code, apiURL, ok := localserver.ParsePairURL(os.Args[1]); ok {
			os.Args = []string{os.Args[0], "open", "--code", code, "--api-url", apiURL}
		}
	}

	if err := rootCmd.Execute(); err != nil {
		os.Exit(1)
	}
}

// ── daemon (background: local pair server + heartbeat) ───────────────────────

func daemonCmd() *cobra.Command {
	return &cobra.Command{
		Use:    "daemon",
		Short:  "Run Bridge in the background (local pair server + heartbeat)",
		Hidden: true,
		RunE: func(cmd *cobra.Command, args []string) error {
			return daemon.Run(cmd.Context())
		},
	}
}

// ── open (invoked from web UI or deep link) ──────────────────────────────────

func openCmd() *cobra.Command {
	var code, apiURL, pairURL string
	c := &cobra.Command{
		Use:   "open",
		Short: "Complete pairing from the web app (auto-starts daemon)",
		RunE: func(cmd *cobra.Command, args []string) error {
			if pairURL != "" {
				var ok bool
				code, apiURL, ok = localserver.ParsePairURL(pairURL)
				if !ok {
					return fmt.Errorf("invalid pair URL")
				}
			}
			if code == "" || apiURL == "" {
				return fmt.Errorf("--code and --api-url required (or --url prism-bridge://pair?...)")
			}

			ctx, cancel := context.WithTimeout(cmd.Context(), 45*time.Second)
			defer cancel()

			result, err := pair.Complete(ctx, code, apiURL)
			if err != nil {
				return err
			}

			if err := daemon.EnsureRunning(); err != nil {
				log.Printf("warn: could not start daemon: %v", err)
			}

			// Auto-install hooks so workspace events flow immediately
			if hookErr := hooks.Install(localserver.DefaultPort); hookErr != nil {
				log.Printf("warn: hook install failed: %v", hookErr)
			} else {
				fmt.Println("✓ Cursor hooks installed (workspace sync enabled)")
			}

			fmt.Printf("✓ Connected as %s\n", result.DeviceName)
			fmt.Printf("✓ Cursor MCP config: %s\n", result.MCPPath)
			fmt.Println("  Restart Cursor once if Prism tools do not appear.")
			fmt.Println("  Then open your project folder in Cursor — Prism will detect it live via hooks.")

			if runtime.GOOS == "windows" {
				fmt.Println("  Select your Cursor project folder to sync with Prism...")
				if err := manage.LaunchPickWorkspace(); err != nil {
					log.Printf("warn: pick-workspace failed: %v", err)
				}
			} else {
				fmt.Println("  If the dashboard still says 'open a project', run:")
				fmt.Println("    prism-bridge sync-workspace --path \"<your-repo-path>\"")
			}
			return nil
		},
	}
	c.Flags().StringVar(&code, "code", "", "Pairing code from web UI")
	c.Flags().StringVar(&apiURL, "api-url", "", "Prism API base URL")
	c.Flags().StringVar(&pairURL, "url", "", "Deep link: prism-bridge://pair?code=...&api=...")
	return c
}

// ── login (CLI fallback) ─────────────────────────────────────────────────────

func loginCmd() *cobra.Command {
	var apiURL string
	c := &cobra.Command{
		Use:   "login [pairing-code]",
		Short: "Pair using a code (prefer Connect in the web app)",
		Args:  cobra.MaximumNArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			code := ""
			if len(args) > 0 {
				code = args[0]
			}
			if code == "" {
				return fmt.Errorf("pairing code required")
			}
			if apiURL == "" {
				apiURL = "http://localhost:8000"
			}

			ctx, cancel := context.WithTimeout(cmd.Context(), 45*time.Second)
			defer cancel()

			result, err := pair.Complete(ctx, code, apiURL)
			if err != nil {
				return err
			}
			_ = daemon.EnsureRunning()

			fmt.Printf("✓ Connected as %s\n", result.DeviceName)
			fmt.Printf("✓ MCP config: %s\n", result.MCPPath)
			if hookErr := hooks.Install(localserver.DefaultPort); hookErr != nil {
				log.Printf("warn: hook install failed: %v", hookErr)
			} else {
				fmt.Println("✓ Cursor hooks installed")
			}
			return nil
		},
	}
	c.Flags().StringVar(&apiURL, "api-url", "", "Prism API URL")
	return c
}

// ── install (copy binary + start daemon) ─────────────────────────────────────

func installCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "install",
		Short: "Install Bridge to ~/.prism/bin and start the background daemon",
		RunE: func(cmd *cobra.Command, args []string) error {
			home, err := os.UserHomeDir()
			if err != nil {
				return err
			}
			binDir := fmt.Sprintf("%s/.prism/bin", home)
			if err := os.MkdirAll(binDir, 0o755); err != nil {
				return err
			}

			exe, err := os.Executable()
			if err != nil {
				return err
			}

			destName := "prism-bridge"
			if runtime.GOOS == "windows" {
				destName = "prism-bridge.exe"
			}
			dest := fmt.Sprintf("%s/%s", binDir, destName)

			src, err := os.ReadFile(exe)
			if err != nil {
				return err
			}
			if err := os.WriteFile(dest, src, 0o755); err != nil {
				return err
			}

			if err := logging.ResetLogsForInstall(version); err != nil {
				log.Printf("warn: log reset failed: %v", err)
			} else {
				fmt.Println("✓ Fresh log files created at ~/.prism/logs/")
			}

			if err := manage.InstallAssets(binDir); err != nil {
				log.Printf("warn: manager script install failed: %v", err)
			}

			fmt.Printf("✓ Installed to %s\n", dest)

			if err := daemon.EnsureRunning(); err != nil {
				return fmt.Errorf("start daemon: %w", err)
			}
			fmt.Println("✓ Background daemon started (local pair server on :3737)")

			if err := launchd.Install(dest); err != nil {
				log.Printf("warn: auto-start service not installed: %v", err)
			}
			return nil
		},
	}
}

// ── start (full: watch workspace + heartbeat) ────────────────────────────────

func startCmd() *cobra.Command {
	var workspace string
	c := &cobra.Command{
		Use:   "start",
		Short: "Start workspace file watcher (optional; daemon handles connect)",
		RunE: func(cmd *cobra.Command, args []string) error {
			cfg, err := config.Load()
			if err != nil {
				return err
			}
			if !cfg.IsLoggedIn() {
				return fmt.Errorf("not connected — use Connect in the Prism web app first")
			}

			if workspace == "" {
				workspace, err = os.Getwd()
				if err != nil {
					return err
				}
			}

			client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
			_ = client.Register(cmd.Context(), api.RegisterRequest{
				DeviceToken:   cfg.DeviceToken,
				DeviceName:    cfg.MachineName,
				ConnectorSlug: "cursor",
			})

			ctx, cancel := signal.NotifyContext(cmd.Context(), syscall.SIGINT, syscall.SIGTERM)
			defer cancel()

			w, err := watcher.New(cfg, workspace)
			if err != nil {
				return err
			}

			go func() { _ = w.Start(ctx) }()

			ticker := time.NewTicker(30 * time.Second)
			defer ticker.Stop()
			for {
				select {
				case <-ctx.Done():
					w.Stop()
					return nil
				case <-ticker.C:
					_, _ = client.Heartbeat(ctx)
				}
			}
		},
	}
	c.Flags().StringVar(&workspace, "workspace", "", "Workspace to watch")
	return c
}

func statusCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "status",
		Short: "Show Bridge status",
		RunE: func(cmd *cobra.Command, args []string) error {
			running := localserver.IsRunning(localserver.DefaultPort)
			fmt.Printf("Daemon       : %s\n", onOff(running))

			cfg, err := config.Load()
			if err != nil || !cfg.IsLoggedIn() {
				fmt.Println("Account      : not connected")
				return nil
			}
			fmt.Printf("Account      : connected (%s)\n", cfg.MachineName)
			fmt.Printf("API          : %s\n", cfg.APIBase())
			mcpURL := fmt.Sprintf("%s/mcp", cfg.APIBase())
			if err := mcp.WriteGlobal(mcpURL, cfg.DeviceToken); err != nil {
				fmt.Printf("Cursor MCP   : sync failed (%v)\n", err)
			}
			mcpPath, _ := mcp.GlobalConfigPath()
			_, mcpConfigured := mcp.PrimaryConfigStatus()
			fmt.Printf("Cursor MCP   : %s (configured=%s)\n", mcpPath, onOff(mcpConfigured))
			fmt.Printf("Hooks        : %s\n", onOff(hooks.IsInstalled()))
			if !hooks.IsInstalled() {
				fmt.Println("  Run: prism-bridge install-hooks")
			}
			fmt.Printf("Log file     : %s\n", logging.DefaultLogPath())
			fmt.Printf("Hook log     : %s\n", logging.HookLogPath())
			fmt.Printf("Auto-start   : %s\n", onOff(launchd.IsInstalled()))
			if running {
				client := &http.Client{Timeout: 2 * time.Second}
				if resp, err := client.Get(fmt.Sprintf("http://127.0.0.1:%d/health", localserver.DefaultPort)); err == nil {
					defer resp.Body.Close()
					var health map[string]interface{}
					if json.NewDecoder(resp.Body).Decode(&health) == nil {
						fmt.Printf("Last hook    : %v (%v)\n", health["last_hook_name"], health["last_hook_at"])
						fmt.Printf("Hook count   : %v\n", health["hook_count"])
						fmt.Printf("Cursor live  : %v\n", health["cursor_live"])
					}
				}
			}
			return nil
		},
	}
}

func logoutCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "logout",
		Short: "Disconnect and remove MCP config (alias for disconnect)",
		RunE: func(cmd *cobra.Command, args []string) error {
			return runDisconnect()
		},
	}
}

func disconnectCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "disconnect",
		Short: "Disconnect Prism Bridge, stop daemon, and remove local Cursor config",
		RunE: func(cmd *cobra.Command, args []string) error {
			return runDisconnect()
		},
	}
}

func runDisconnect() error {
	if err := disconnect.Full(); err != nil {
		return err
	}
	fmt.Println("Disconnected.")
	fmt.Println("  Local bridge stopped. Reconnect from the Prism web app when ready.")
	return nil
}

func manageCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "manage",
		Short: "Open Prism Bridge manager (status + disconnect)",
		RunE: func(cmd *cobra.Command, args []string) error {
			return manage.Launch()
		},
	}
}

func syncWorkspaceCmd() *cobra.Command {
	var workspacePath string
	c := &cobra.Command{
		Use:   "sync-workspace",
		Short: "Manually report the open Cursor workspace to Prism",
		RunE: func(cmd *cobra.Command, args []string) error {
			root := workspacePath
			if root == "" {
				var err error
				root, err = os.Getwd()
				if err != nil {
					return err
				}
			}
			abs, err := filepath.Abs(workspace.NormalizePath(root))
			if err != nil {
				return err
			}

			ctx, cancel := context.WithTimeout(cmd.Context(), 15*time.Second)
			defer cancel()
			if err := daemon.EnsureRunning(); err != nil {
				return fmt.Errorf("start daemon: %w", err)
			}
			if err := workspace.ReportOpened(ctx, abs, "sync-workspace"); err != nil {
				return err
			}
			fmt.Printf("✓ Reported workspace to Prism: %s\n", abs)
			fmt.Println("  Check the Prism dashboard Active workspace card in ~10 seconds.")
			return nil
		},
	}
	c.Flags().StringVar(&workspacePath, "path", "", "Workspace root path (defaults to current directory)")
	return c
}

func pickWorkspaceCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "pick-workspace",
		Short: "Pick a project folder and sync it to Prism (Windows GUI)",
		RunE: func(cmd *cobra.Command, args []string) error {
			if runtime.GOOS != "windows" {
				return fmt.Errorf("pick-workspace is only available on Windows — use sync-workspace --path instead")
			}
			return manage.LaunchPickWorkspace()
		},
	}
}

// ── install-hooks (write ~/.cursor/hooks.json) ───────────────────────────────

func installHooksCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "install-hooks",
		Short: "Install Cursor user hooks so Prism gets notified when you open a workspace",
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := hooks.Install(localserver.DefaultPort); err != nil {
				return fmt.Errorf("install hooks: %w", err)
			}
			fmt.Println("✓ Cursor hooks installed.")
			fmt.Println("  Restart Cursor, then open your project folder.")
			fmt.Println("  If the dashboard still shows no workspace, run:")
			fmt.Println("    prism-bridge sync-workspace --path \"<your-repo-path>\"")
			return nil
		},
	}
}

// ── install-service (macOS launchd / Linux systemd) ─────────────────────────

func installServiceCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "install-service",
		Short: "Install Prism Bridge as a background service (auto-starts on login)",
		RunE: func(cmd *cobra.Command, args []string) error {
			exe, err := os.Executable()
			if err != nil {
				return err
			}
			if err := launchd.Install(exe); err != nil {
				return fmt.Errorf("install service: %w", err)
			}
			return nil
		},
	}
}

func onOff(v bool) string {
	if v {
		return "running"
	}
	return "stopped"
}
