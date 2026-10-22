<#
.SYNOPSIS
    Starts the Baymax 24/7 background daemon silently.
#>

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$DaemonScript = Join-Path $ProjectRoot "companion\daemon.py"

Start-Process -FilePath $PythonwExe -ArgumentList "`"$DaemonScript`"" -WorkingDirectory $ProjectRoot -WindowStyle Hidden
Write-Host "[Baymax 24/7 Daemon started in background! Check your taskbar.]" -ForegroundColor Green
