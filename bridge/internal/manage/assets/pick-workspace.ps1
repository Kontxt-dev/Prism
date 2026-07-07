# Prompt the user to pick their Cursor project folder and sync it to Prism.
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms

$Bin = Join-Path $env:USERPROFILE '.prism\bin\prism-bridge.exe'
if (-not (Test-Path -LiteralPath $Bin)) {
    [System.Windows.Forms.MessageBox]::Show(
        'Prism Bridge is not installed yet.',
        'Prism Bridge',
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Warning
    ) | Out-Null
    exit 1
}

$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Select the project folder you have open in Cursor'
$dialog.UseDescriptionForTitle = $true

$result = $dialog.ShowDialog()
if ($result -ne [System.Windows.Forms.DialogResult]::OK) {
    exit 0
}

$path = $dialog.SelectedPath
if ([string]::IsNullOrWhiteSpace($path)) {
    exit 0
}

$output = & $Bin sync-workspace --path $path 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    [System.Windows.Forms.MessageBox]::Show(
        "Could not sync workspace:`n$output",
        'Prism Bridge',
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error
    ) | Out-Null
    exit 1
}

[System.Windows.Forms.MessageBox]::Show(
    "Workspace synced to Prism:`n$path`n`nCheck the Prism dashboard in ~10 seconds.",
    'Prism Bridge',
    [System.Windows.Forms.MessageBoxButtons]::OK,
    [System.Windows.Forms.MessageBoxIcon]::Information
) | Out-Null
