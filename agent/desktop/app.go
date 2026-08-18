package desktop

import (
	"context"
	"fmt"
	"os"
	"strings"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/repos"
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
}

func (a *App) Shutdown(ctx context.Context) {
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
	return repoListToMaps(a.rt.DiscoverRepos())
}

// BrowseForRepoFolder opens a native OS folder picker so the user can select
// any repo to index, not just ones under the auto-discovery scan roots.
// Returns "" (no error) if the user cancels.
func (a *App) BrowseForRepoFolder() (string, error) {
	return runtime.OpenDirectoryDialog(a.ctx, runtime.OpenDialogOptions{
		Title: "Select a repository to index",
	})
}

// AddManualRepo registers a user-picked folder so it's reported to Prism in
// the next heartbeat, alongside auto-discovered repos.
func (a *App) AddManualRepo(path string) (map[string]string, error) {
	repo, err := a.rt.AddManualRepo(path)
	if err != nil {
		return nil, err
	}
	return map[string]string{
		"path": repo.Path, "name": repo.Name,
		"remote_url": repo.RemoteURL, "branch": repo.Branch,
	}, nil
}

func (a *App) RemoveManualRepo(path string) error {
	return a.rt.RemoveManualRepo(path)
}

func (a *App) ListManualRepos() []map[string]string {
	return repoListToMaps(a.rt.ListManualRepos())
}

func repoListToMaps(list []repos.Repo) []map[string]string {
	out := make([]map[string]string, 0, len(list))
	for _, repo := range list {
		out = append(out, map[string]string{
			"path": repo.Path, "name": repo.Name,
			"remote_url": repo.RemoteURL, "branch": repo.Branch,
		})
	}
	return out
}

// LoadConfig exposes config for tests.
func (a *App) LoadConfig() (store.Config, error) {
	return store.LoadConfig()
}
