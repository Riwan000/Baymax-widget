<#
.SYNOPSIS
    Starts the Rafiq 24/7 background daemon silently.
#>

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$AppScript = Join-Path $ProjectRoot "app.py"

# Starting him by hand also switches him back on.
Remove-Item -Path (Join-Path $HOME ".claude\widget-status\_off") -Force -ErrorAction SilentlyContinue

# Clean up stale locks if process not running
$LockPath = Join-Path $HOME ".claude\widget-status\_widget.lock"
if (Test-Path $LockPath) {
    $existing = Get-Process -Name pythonw -ErrorAction SilentlyContinue
    if (-not $existing) {
        Remove-Item -Path $LockPath -Force -ErrorAction SilentlyContinue
    }
}

Start-Process -FilePath $PythonwExe -ArgumentList "`"$AppScript`"" -WorkingDirectory $ProjectRoot -WindowStyle Hidden
Write-Host "[Rafiq 24/7 Daemon started in background! Check your taskbar.]" -ForegroundColor Green
