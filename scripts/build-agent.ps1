$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\agent"
if (-not (Get-Command wails -ErrorAction SilentlyContinue)) {
  Write-Host "Install Wails: go install github.com/wailsapp/wails/v2/cmd/wails@latest"
  exit 1
}
go mod tidy
wails build -clean
Write-Host "Built: agent\build\bin\PrismAgent.exe"
