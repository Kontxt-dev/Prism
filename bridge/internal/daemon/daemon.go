package daemon

import (
	"context"
	"log"
	"os"
	"os/exec"
	"os/signal"
	"syscall"
	"time"

	"github.com/prism-app/prism-bridge/internal/api"
	"github.com/prism-app/prism-bridge/internal/config"
	"github.com/prism-app/prism-bridge/internal/localserver"
)

// Run starts the background daemon: local pair server + heartbeat loop.
func Run(ctx context.Context) error {
	srv := localserver.New(localserver.DefaultPort, localserver.DefaultAllowedOrigins(), nil)

	ctx, cancel := signal.NotifyContext(ctx, syscall.SIGINT, syscall.SIGTERM)
	defer cancel()

	errCh := make(chan error, 1)
	go func() {
		errCh <- srv.ListenAndServe(ctx)
	}()

	go runHeartbeat(ctx)

	select {
	case <-ctx.Done():
		return nil
	case err := <-errCh:
		return err
	}
}

func runHeartbeat(ctx context.Context) {
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()

	for {
		cfg, err := config.Load()
		if err != nil || !cfg.IsLoggedIn() {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				continue
			}
		}

		client := api.NewClient(cfg.APIBase()).WithToken(cfg.DeviceToken)
		if err := client.Heartbeat(ctx); err != nil {
			log.Printf("heartbeat: %v", err)
		}

		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// EnsureRunning starts the daemon in the background if not already listening.
func EnsureRunning() error {
	if localserver.IsRunning(localserver.DefaultPort) {
		return nil
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}

	cmd := exec.Command(exe, "daemon")
	detach(cmd)
	return cmd.Start()
}
