package desktop

import (
	"context"
	"fmt"
	"os"
	"strings"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/hotkey"
	"github.com/prism-app/prism-agent/internal/integrations"
	"github.com/prism-app/prism-agent/internal/store"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

const agentVersion = "1.0.0"

type App struct {
	ctx context.Context
	rt  *agent.Runtime
}

func NewApp() *App {
	return &App{rt: agent.NewRuntime()}
}

func (a *App) Startup(ctx context.Context) {
	a.ctx = ctx
	if a.rt.IsConnected() {
		a.rt.StartDaemon()
	}
	_ = hotkey.StartCtrlAltP(func() {
		enabled, err := a.ToggleAutoAttach()
		if err != nil {
			return
		}
		if a.ctx != nil {
			runtime.EventsEmit(a.ctx, "prism:auto-attach", enabled)
		}
	})
}

func (a *App) Shutdown(ctx context.Context) {
	hotkey.Stop()
	a.rt.StopDaemon()
}

func (a *App) GetVersion() string {
	return agentVersion
}

func (a *App) GetStatus() agent.Status {
	return a.rt.GetStatus()
}

func (a *App) GetAPIURL() string {
	return a.rt.GetAPIURL()
}

func (a *App) SetAPIURL(url string) error {
	a.rt.SetAPIURL(strings.TrimSpace(url))
	return a.rt.SaveAPIURL()
}

func (a *App) IsConnected() bool {
	return a.rt.IsConnected()
}

func (a *App) PairWithCode(code string) (string, error) {
	normalized := strings.ToUpper(strings.TrimSpace(code))
	if len(normalized) < 5 {
		return "", fmt.Errorf("enter the pairing code from prism.app")
	}
	id, err := a.rt.Pair(normalized)
	if err != nil {
		return "", err
	}
	return id, nil
}

func (a *App) Disconnect() error {
	return a.rt.Disconnect()
}

func (a *App) OpenDashboard() error {
	url := strings.TrimRight(a.rt.GetAPIURL(), "/")
	if url == "" {
		return fmt.Errorf("set your Prism API URL first")
	}
	frontend := os.Getenv("PRISM_FRONTEND_URL")
	if frontend == "" {
		frontend = "http://localhost:3000"
	}
	runtime.BrowserOpenURL(a.ctx, strings.TrimRight(frontend, "/")+"/app/projects")
	return nil
}

func (a *App) DiscoverRepos() []map[string]string {
	repos := a.rt.DiscoverRepos()
	out := make([]map[string]string, 0, len(repos))
	for _, repo := range repos {
		out = append(out, map[string]string{
			"path": repo.Path, "name": repo.Name,
			"remote_url": repo.RemoteURL, "branch": repo.Branch,
		})
	}
	return out
}

func (a *App) LoadConfig() (store.Config, error) {
	return store.LoadConfig()
}

func (a *App) GetAutoAttach() bool {
	s, err := store.LoadSettings()
	if err != nil {
		return true
	}
	return s.AutoAttach
}

func (a *App) SetAutoAttach(enabled bool) error {
	s, err := store.LoadSettings()
	if err != nil {
		s = store.DefaultSettings()
	}
	s.AutoAttach = enabled
	return store.SaveSettings(s)
}

func (a *App) ToggleAutoAttach() (bool, error) {
	s, err := store.LoadSettings()
	if err != nil {
		s = store.DefaultSettings()
	}
	s.AutoAttach = !s.AutoAttach
	if err := store.SaveSettings(s); err != nil {
		return s.AutoAttach, err
	}
	return s.AutoAttach, nil
}

func (a *App) GetIntegrationsStatus() map[string]any {
	return integrations.Status()
}

func (a *App) SetActiveProject(projectID string) error {
	s, err := store.LoadSettings()
	if err != nil {
		s = store.DefaultSettings()
	}
	s.ProjectID = strings.TrimSpace(projectID)
	if err := store.SaveSettings(s); err != nil {
		return err
	}
	// Also persist on agent-config for indexing continuity.
	cfg, err := store.LoadConfig()
	if err != nil {
		return nil
	}
	cfg.ProjectID = s.ProjectID
	return store.SaveConfig(cfg)
}

func (a *App) GetActiveProject() string {
	s, _ := store.LoadSettings()
	if s.ProjectID != "" {
		return s.ProjectID
	}
	cfg, _ := store.LoadConfig()
	return cfg.ProjectID
}

func (a *App) EnableCursor() (string, error) {
	return integrations.EnableCursor()
}

func (a *App) DisableCursor() (string, error) {
	return integrations.DisableCursor()
}

func (a *App) EnableClaudeCode() (string, error) {
	return integrations.EnableClaudeCode()
}

func (a *App) DisableClaudeCode() (string, error) {
	return integrations.DisableClaudeCode()
}
