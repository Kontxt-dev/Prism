package desktop

import (
	"context"
	"fmt"
	"os"
	"strings"

	"github.com/prism-app/prism-agent/internal/agent"
	"github.com/prism-app/prism-agent/internal/autostart"
	"github.com/prism-app/prism-agent/internal/repos"
	"github.com/prism-app/prism-agent/internal/store"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

const agentVersion = "1.0.0"

// minWindowHeight keeps the window usable if the page ever reports a
// nonsensical content height.
const minWindowHeight = 200

type App struct {
	ctx context.Context
	rt  *agent.Runtime
}

func NewApp() *App {
	return &App{rt: agent.NewRuntime()}
}

func (a *App) Startup(ctx context.Context) {
	a.ctx = ctx
	// If the binary moved since auto launch was switched on, repoint the entry.
	_ = autostart.Sync()
	if a.rt.IsConnected() {
		a.rt.StartDaemon()
	}
}

// FitWindowToContent sizes the window so the whole page is visible without a
// scrollbar. contentHeight is the rendered height of the page, viewportHeight
// the webview's inner height — the difference against the current window size
// gives us the OS chrome (title bar, borders) to add on top.
func (a *App) FitWindowToContent(contentHeight, viewportHeight int) {
	if a.ctx == nil || contentHeight <= 0 || viewportHeight <= 0 {
		return
	}
	width, height := runtime.WindowGetSize(a.ctx)
	chrome := height - viewportHeight
	if chrome < 0 {
		chrome = 0
	}
	target := contentHeight + chrome
	if maxHeight := a.maxWindowHeight(); maxHeight > 0 && target > maxHeight {
		target = maxHeight
	}
	if target < minWindowHeight {
		target = minWindowHeight
	}
	if target == height {
		return
	}
	runtime.WindowSetSize(a.ctx, width, target)
}

// maxWindowHeight is the usable height of the screen the window is on, leaving
// room for the taskbar/dock. Returns 0 when the screen can't be determined.
func (a *App) maxWindowHeight() int {
	screens, err := runtime.ScreenGetAll(a.ctx)
	if err != nil {
		return 0
	}
	height := 0
	for _, screen := range screens {
		size := screen.Size.Height
		if size == 0 {
			size = screen.Height
		}
		if screen.IsCurrent {
			height = size
			break
		}
		if screen.IsPrimary && height == 0 {
			height = size
		}
	}
	if height == 0 {
		return 0
	}
	return height - 80
}

// IsAutoLaunchSupported reports whether the launch-at-login toggle applies to
// this platform.
func (a *App) IsAutoLaunchSupported() bool {
	return autostart.Supported()
}

// IsAutoLaunchEnabled reports whether Prism Agent starts when the user signs in.
func (a *App) IsAutoLaunchEnabled() (bool, error) {
	return autostart.Enabled()
}

// SetAutoLaunch adds or removes Prism Agent from the OS startup apps.
func (a *App) SetAutoLaunch(enabled bool) error {
	if err := autostart.SetEnabled(enabled); err != nil {
		return fmt.Errorf("could not update startup apps: %w", err)
	}
	return nil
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
