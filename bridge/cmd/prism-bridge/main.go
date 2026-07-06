// prism-bridge — Cursor-to-Prism local bridge daemon.
//
// Commands:
//   prism-bridge login  <pairing-code>   — exchange code for device token
//   prism-bridge start  [workspace]      — start watching + heartbeat loop
//   prism-bridge status                  — print current config
//   prism-bridge logout                  — remove stored device token
package main

import (
	"bufio"
	"context"
	"fmt"
	"log"
	"os"
	"os/signal"
	"runtime"
	"strings"
	"syscall"
	"time"

	"github.com/spf13/cobra"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/mcp"
	"github.com/prism-app/prism-bridge/internal/watcher"
)

var version = "0.1.0"

func main() {
	rootCmd := &cobra.Command{
		Use:   "prism-bridge",
		Short: "Prism Bridge — connects your local Cursor workspace to Prism",
		Version: version,
	}

	rootCmd.AddCommand(loginCmd(), startCmd(), statusCmd(), logoutCmd())

	if err := rootCmd.Execute(); err != nil {
		os.Exit(1)
	}
}

// ── login ────────────────────────────────────────────────────────────────────

func loginCmd() *cobra.Command {
	var apiURL string
	cmd := &cobra.Command{
		Use:   "login [pairing-code]",
		Short: "Pair this machine with Prism using the 8-char code shown in the web UI",
		Args:  cobra.MaximumNArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			pairingCode := ""
			if len(args) > 0 {
				pairingCode = args[0]
			}
			if pairingCode == "" {
				fmt.Print("Enter your Prism pairing code (e.g. ABCD-1234): ")
				scanner := bufio.NewScanner(os.Stdin)
				scanner.Scan()
				pairingCode = strings.TrimSpace(scanner.Text())
			}
			if len(pairingCode) != 9 {
				return fmt.Errorf("pairing code must be in format XXXX-XXXX (9 chars)")
			}

			deviceName, _ := os.Hostname()
			if deviceName == "" {
				deviceName = fmt.Sprintf("my-%s-machine", runtime.GOOS)
			}

			if apiURL == "" {
				apiURL = "http://localhost:8000"
			}

			client := api.NewClient(apiURL)
			resp, err := client.ExchangePairingCode(cmd.Context(), api.PairExchangeRequest{
				PairingCode:   pairingCode,
				DeviceName:    deviceName,
				ConnectorSlug: "cursor",
			})
			if err != nil {
				return fmt.Errorf("exchange failed: %w", err)
			}

			cfg := &config.Config{
				APIBaseURL:  apiURL,
				DeviceToken: resp.DeviceToken,
				MachineName: deviceName,
			}
			if err := cfg.Save(); err != nil {
				return fmt.Errorf("saving config: %w", err)
			}

			// Write Cursor mcp.json
			mcpURL := fmt.Sprintf("%s/mcp", apiURL)
			if err := mcp.WriteGlobal(mcpURL, resp.DeviceToken); err != nil {
				fmt.Printf("Warning: could not write Cursor mcp.json: %v\n", err)
			} else {
				mcpPath, _ := mcp.GlobalConfigPath()
				fmt.Printf("✓ Cursor MCP config written to %s\n", mcpPath)
			}

			fmt.Printf("✓ Logged in as %s\n", deviceName)
			fmt.Printf("  Device token stored. Start the daemon with:\n")
			fmt.Printf("    prism-bridge start\n")
			return nil
		},
	}
	cmd.Flags().StringVar(&apiURL, "api-url", "", "Override API base URL (default: http://localhost:8000)")
	return cmd
}

// ── start ────────────────────────────────────────────────────────────────────

func startCmd() *cobra.Command {
	var workspace string
	cmd := &cobra.Command{
		Use:   "start",
		Short: "Start the Bridge daemon (watch workspace + send heartbeats)",
		RunE: func(cmd *cobra.Command, args []string) error {
			cfg, err := config.Load()
			if err != nil {
				return fmt.Errorf("load config: %w", err)
			}
			if !cfg.IsLoggedIn() {
				return fmt.Errorf("not logged in — run `prism-bridge login` first")
			}

			if workspace == "" {
				workspace, err = os.Getwd()
				if err != nil {
					return err
				}
			}

			client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)

			// Register on startup
			if err := client.Register(cmd.Context(), api.RegisterRequest{
				DeviceToken:   cfg.DeviceToken,
				DeviceName:    cfg.MachineName,
				ConnectorSlug: "cursor",
			}); err != nil {
				log.Printf("warn: register failed: %v", err)
			}

			fmt.Printf("Prism Bridge v%s started\n", version)
			fmt.Printf("  Workspace : %s\n", workspace)
			fmt.Printf("  API       : %s\n", cfg.APIBase())
			fmt.Printf("  Machine   : %s\n", cfg.MachineName)

			ctx, cancel := signal.NotifyContext(cmd.Context(), syscall.SIGINT, syscall.SIGTERM)
			defer cancel()

			// Start file watcher
			w, err := watcher.New(cfg, workspace)
			if err != nil {
				return fmt.Errorf("watcher init: %w", err)
			}

			watchErr := make(chan error, 1)
			go func() {
				watchErr <- w.Start(ctx)
			}()

			// Heartbeat loop — every 30s
			heartbeatTicker := time.NewTicker(30 * time.Second)
			defer heartbeatTicker.Stop()

			for {
				select {
				case <-ctx.Done():
					w.Stop()
					fmt.Println("\nBridge stopped.")
					return nil
				case err := <-watchErr:
					if err != nil {
						log.Printf("watcher error: %v", err)
					}
					return nil
				case <-heartbeatTicker.C:
					if err := client.Heartbeat(ctx); err != nil {
						log.Printf("heartbeat failed: %v", err)
					}
				}
			}
		},
	}
	cmd.Flags().StringVar(&workspace, "workspace", "", "Workspace directory to watch (default: current dir)")
	return cmd
}

// ── status ───────────────────────────────────────────────────────────────────

func statusCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "status",
		Short: "Show current Bridge configuration",
		RunE: func(cmd *cobra.Command, args []string) error {
			cfg, err := config.Load()
			if err != nil {
				return err
			}
			if !cfg.IsLoggedIn() {
				fmt.Println("Not logged in. Run `prism-bridge login` to pair with Prism.")
				return nil
			}
			fmt.Printf("Logged in\n")
			fmt.Printf("  API URL     : %s\n", cfg.APIBase())
			fmt.Printf("  Machine     : %s\n", cfg.MachineName)
			fmt.Printf("  Token prefix: %s...\n", cfg.DeviceToken[:12])

			mcpPath, _ := mcp.GlobalConfigPath()
			if _, err := os.Stat(mcpPath); err == nil {
				fmt.Printf("  MCP config  : %s\n", mcpPath)
			} else {
				fmt.Printf("  MCP config  : not found — re-run `prism-bridge login`\n")
			}
			return nil
		},
	}
}

// ── logout ───────────────────────────────────────────────────────────────────

func logoutCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "logout",
		Short: "Remove stored device token and MCP configuration",
		RunE: func(cmd *cobra.Command, args []string) error {
			cfg, err := config.Load()
			if err != nil {
				return err
			}
			cfg.DeviceToken = ""
			if err := cfg.Save(); err != nil {
				return err
			}
			if err := mcp.RemoveGlobal(); err != nil {
				fmt.Printf("Warning: could not remove MCP entry: %v\n", err)
			}
			fmt.Println("Logged out. Run `prism-bridge login` to re-pair.")
			return nil
		},
	}
}
