<#
.SYNOPSIS
    Starts the Baymax 24/7 background daemon silently.
#>

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$AppScript = Join-Path $ProjectRoot "app.py"

# Clean up stale locks if process not running
$LockPath = Join-Path $HOME ".claude\widget-status\_widget.lock"
if (Test-Path $LockPath) {
    $existing = Get-Process -Name pythonw -ErrorAction SilentlyContinue
    if (-not $existing) {
        Remove-Item -Path $LockPath -Force -ErrorAction SilentlyContinue
    }
}

Start-Process -FilePath $PythonwExe -ArgumentList "`"$AppScript`"" -WorkingDirectory $ProjectRoot -WindowStyle Hidden
Write-Host "[Baymax 24/7 Daemon started in background! Check your taskbar.]" -ForegroundColor Green
