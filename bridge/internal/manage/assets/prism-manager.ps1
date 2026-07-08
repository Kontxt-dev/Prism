# Prism Bridge Manager — Windows control panel (WinForms)
$ErrorActionPreference = 'SilentlyContinue'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$Bin = Join-Path $env:USERPROFILE '.prism\bin\prism-bridge.exe'
$LogFile = Join-Path $env:USERPROFILE '.prism\logs\prism-bridge.log'

function Test-BridgeInstalled {
    return (Test-Path -LiteralPath $Bin)
}

function Get-BridgeStatus {
    $daemon = 'stopped'
    $account = 'not connected'
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:3737/health' -TimeoutSec 2
        if ($health.status -eq 'ok') { $daemon = 'running' }
    } catch {}

    if (Test-BridgeInstalled) {
        $output = & $Bin status 2>&1 | Out-String
        if ($output -match 'Account\s*:\s*connected') {
            if ($output -match 'Account\s*:\s*connected \((.+)\)') {
                $account = "connected ($($Matches[1]))"
            } else {
                $account = 'connected'
            }
        }
    }
    return @{ Daemon = $daemon; Account = $account }
}

function Update-StatusLabel {
    param($Label)
    $s = Get-BridgeStatus
    $Label.Text = "Daemon: $($s.Daemon)`nAccount: $($s.Account)"
}

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Prism Bridge'
$form.Size = New-Object System.Drawing.Size(420, 330)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.TopMost = $false

$title = New-Object System.Windows.Forms.Label
$title.Location = New-Object System.Drawing.Point(24, 20)
$title.Size = New-Object System.Drawing.Size(360, 28)
$title.Font = New-Object System.Drawing.Font('Segoe UI', 12, [System.Drawing.FontStyle]::Bold)
$title.Text = 'Prism Bridge Manager'
$form.Controls.Add($title)

$status = New-Object System.Windows.Forms.Label
$status.Location = New-Object System.Drawing.Point(24, 60)
$status.Size = New-Object System.Drawing.Size(360, 48)
$status.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$status.Text = 'Checking status...'
$form.Controls.Add($status)

$hint = New-Object System.Windows.Forms.Label
$hint.Location = New-Object System.Drawing.Point(24, 115)
$hint.Size = New-Object System.Drawing.Size(360, 48)
$hint.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$hint.ForeColor = [System.Drawing.Color]::Gray
$hint.Text = 'Works in the background after Connect. Open the Prism web app to sync projects — no commands needed.'
$form.Controls.Add($hint)

$disconnectBtn = New-Object System.Windows.Forms.Button
$disconnectBtn.Location = New-Object System.Drawing.Point(24, 175)
$disconnectBtn.Size = New-Object System.Drawing.Size(160, 36)
$disconnectBtn.Text = 'Disconnect'
$disconnectBtn.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$form.Controls.Add($disconnectBtn)

$closeBtn = New-Object System.Windows.Forms.Button
$closeBtn.Location = New-Object System.Drawing.Point(224, 175)
$closeBtn.Size = New-Object System.Drawing.Size(160, 36)
$closeBtn.Text = 'Close'
$closeBtn.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$form.Controls.Add($closeBtn)

$logsBtn = New-Object System.Windows.Forms.Button
$logsBtn.Location = New-Object System.Drawing.Point(24, 225)
$logsBtn.Size = New-Object System.Drawing.Size(360, 32)
$logsBtn.Text = 'Open logs folder'
$logsBtn.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($logsBtn)

$refreshBtn = New-Object System.Windows.Forms.Button
$refreshBtn.Location = New-Object System.Drawing.Point(24, 265)
$refreshBtn.Size = New-Object System.Drawing.Size(360, 32)
$refreshBtn.Text = 'Refresh status'
$refreshBtn.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($refreshBtn)

if (-not (Test-BridgeInstalled)) {
    $status.Text = "Bridge is not installed.`nUse Connect in the Prism web app to install."
    $disconnectBtn.Enabled = $false
} else {
    Update-StatusLabel $status
}

$disconnectBtn.Add_Click({
    if (-not (Test-BridgeInstalled)) { return }
    $confirm = [System.Windows.Forms.MessageBox]::Show(
        'Disconnect Prism Bridge on this computer?',
        'Confirm disconnect',
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Question
    )
    if ($confirm -ne [System.Windows.Forms.DialogResult]::Yes) { return }

    $disconnectBtn.Enabled = $false
    $output = & $Bin disconnect 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0 -and $output -notmatch 'Disconnected') {
        [System.Windows.Forms.MessageBox]::Show(
            "Disconnect failed:`n$output",
            'Error',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    } else {
        [System.Windows.Forms.MessageBox]::Show(
            "Prism Bridge disconnected.`nRestart Cursor if MCP tools still appear.",
            'Disconnected',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Information
        ) | Out-Null
    }
    Update-StatusLabel $status
    $disconnectBtn.Enabled = $true
})

$closeBtn.Add_Click({ $form.Close() })
$refreshBtn.Add_Click({ Update-StatusLabel $status })
$logsBtn.Add_Click({
    $dir = Split-Path -Parent $LogFile
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    if (Test-Path -LiteralPath $LogFile) {
        Invoke-Item $LogFile
    } else {
        Invoke-Item $dir
    }
})

[void]$form.ShowDialog()
