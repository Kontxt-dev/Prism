param(
    [string]$Platform = "windows-amd64",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$agentDir = Join-Path $root "agent"
$releasesDir = Join-Path $root "releases\agent"

if (-not $Version) {
    $Version = (Get-Content (Join-Path $agentDir "VERSION") -Raw).Trim()
}

$platformMap = @{
    "windows-amd64" = @{ Wails = "windows/amd64"; Ext = "zip" }
    "darwin-arm64"  = @{ Wails = "darwin/arm64"; Ext = "zip" }
    "darwin-amd64"  = @{ Wails = "darwin/amd64"; Ext = "zip" }
    "linux-amd64"   = @{ Wails = "linux/amd64"; Ext = "zip" }
}

if (-not $platformMap.ContainsKey($Platform)) {
    throw "Unknown platform: $Platform"
}

if (-not (Get-Command wails -ErrorAction SilentlyContinue)) {
    Write-Host "Install Wails: go install github.com/wailsapp/wails/v2/cmd/wails@latest"
    exit 1
}

Push-Location $agentDir
try {
    go mod tidy
    wails build -clean -platform $platformMap[$Platform].Wails
    $goos = ($platformMap[$Platform].Wails -split "/")[0]
    $goarch = ($platformMap[$Platform].Wails -split "/")[1]
    $ext = ""
    if ($goos -eq "windows") { $ext = ".exe" }
    $env:GOOS = $goos
    $env:GOARCH = $goarch
    $env:CGO_ENABLED = "0"
    go build -o (Join-Path "build\bin" "prism-agent$ext") ./cmd/prism-agent
    go build -o (Join-Path "build\bin" "prism-mcp$ext") ./cmd/prism-mcp
    Remove-Item Env:GOOS -ErrorAction SilentlyContinue
    Remove-Item Env:GOARCH -ErrorAction SilentlyContinue
    Remove-Item Env:CGO_ENABLED -ErrorAction SilentlyContinue
} finally {
    Pop-Location
}

$binDir = Join-Path $agentDir "build\bin"
if (-not (Test-Path $binDir)) {
    throw "Build output not found at $binDir"
}

New-Item -ItemType Directory -Force -Path $releasesDir | Out-Null
$archiveName = "PrismAgent-$Version-$Platform.zip"
$archivePath = Join-Path $releasesDir $archiveName
if (Test-Path $archivePath) { Remove-Item $archivePath -Force }

Compress-Archive -Path (Join-Path $binDir "*") -DestinationPath $archivePath -Force
$hash = (Get-FileHash $archivePath -Algorithm SHA256).Hash.ToLower()
$size = (Get-Item $archivePath).Length

$manifestPath = Join-Path $releasesDir "manifest.json"
$manifest = @{
    version = $Version
    released_at = (Get-Date -Format "yyyy-MM-dd")
    notes = "Prism Agent desktop app for local code indexing."
}

$artifacts = [System.Collections.ArrayList]@()
if (Test-Path $manifestPath) {
    $parsed = Get-Content $manifestPath -Raw | ConvertFrom-Json
    if ($parsed.artifacts) {
        foreach ($item in $parsed.artifacts) {
            if ($item.platform -ne $Platform) {
                [void]$artifacts.Add(@{
                    platform = $item.platform
                    arch = $item.arch
                    filename = $item.filename
                    size_bytes = $item.size_bytes
                    sha256 = $item.sha256
                })
            }
        }
    }
    if ($parsed.notes) { $manifest["notes"] = $parsed.notes }
}

[void]$artifacts.Add(@{
    platform = $Platform
    arch = ($Platform -split "-")[-1]
    filename = $archiveName
    size_bytes = $size
    sha256 = $hash
})

$manifest["version"] = $Version
$manifest["artifacts"] = $artifacts.ToArray()
$json = $manifest | ConvertTo-Json -Depth 6
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText($manifestPath, $json, $utf8NoBom)

Write-Host "Packaged $archivePath ($size bytes)"
Write-Host "Updated $manifestPath"
