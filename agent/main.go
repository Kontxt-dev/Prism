package main

import (
	"embed"

	"github.com/prism-app/prism-agent/desktop"
	"github.com/prism-app/prism-agent/internal/autostart"
	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
)

//go:embed desktop/frontend/dist
var assets embed.FS

func main() {
	app := desktop.NewApp()
	// When the OS launches us at login, come up minimised instead of stealing
	// focus from whatever the user is doing.
	startState := options.Normal
	if autostart.LaunchedAtStartup() {
		startState = options.Minimised
	}
	err := wails.Run(&options.App{
		Title: "Prism Agent",
		Width: 520,
		// The window resizes itself to the page height on load; these are only
		// the pre-render defaults. MinHeight stays low so it can shrink.
		Height:           720,
		MinWidth:         420,
		MinHeight:        240,
		WindowStartState: startState,
		AssetServer: &assetserver.Options{
			Assets: assets,
		},
		BackgroundColour: &options.RGBA{R: 5, G: 8, B: 16, A: 255},
		OnStartup:        app.Startup,
		OnShutdown:       app.Shutdown,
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
