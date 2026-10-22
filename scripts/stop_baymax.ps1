<#
.SYNOPSIS
    Stops running Baymax daemon instances and unlocks status file.
#>

$LockPath = Join-Path $HOME ".claude\widget-status\_baymax_daemon.lock"
if (Test-Path $LockPath) {
    Remove-Item -Path $LockPath -Force -ErrorAction SilentlyContinue
}

# Find pythonw processes running companion\daemon.py
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object {
    $_.CommandLine -match "companion\\daemon\.py"
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force
    Write-Host "[Stopped Baymax process PID $($_.ProcessId)]" -ForegroundColor Yellow
}

Write-Host "[Baymax 24/7 Daemon stopped.]" -ForegroundColor Green
