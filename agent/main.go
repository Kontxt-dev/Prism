package main

import (
	"context"
	"embed"

	"github.com/prism-app/prism-agent/desktop"
	"github.com/prism-app/prism-agent/internal/autostart"
	"github.com/prism-app/prism-agent/internal/store"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

//go:embed desktop/frontend/dist
var assets embed.FS

func main() {
	app := desktop.NewApp()
	cfg, _ := store.LoadConfig()
	startState := options.Normal
	startHidden := false
	if autostart.LaunchedAtStartup() {
		if cfg.RunInBackground {
			startHidden = true
		} else {
			startState = options.Minimised
		}
	}
	err := wails.Run(&options.App{
		Title:            "Prism Agent",
		Width:            520,
		Height:           720,
		MinWidth:         420,
		MinHeight:        240,
		WindowStartState: startState,
		StartHidden:      startHidden,
		AssetServer: &assetserver.Options{
			Assets: assets,
		},
		BackgroundColour: &options.RGBA{R: 5, G: 8, B: 16, A: 255},
		OnStartup:        app.Startup,
		OnShutdown:       app.Shutdown,
		OnBeforeClose: func(ctx context.Context) bool {
			if !app.ShouldHideOnClose() {
				return false
			}
			wailsruntime.WindowHide(ctx)
			return true
		},
		SingleInstanceLock: &options.SingleInstanceLock{
			UniqueId: "app.prism.agent",
			OnSecondInstanceLaunch: func(data options.SecondInstanceData) {
				if autostart.IsStartupArgs(data.Args) {
					return
				}
				app.ShowWindow()
			},
		},
		Bind: []interface{}{
			app,
		},
		Windows: &windows.Options{
			WebviewIsTransparent: false,
			WindowIsTranslucent:  false,
		},
	})
	if err != nil {
		panic(err)
	}
}
