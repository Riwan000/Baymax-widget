<#
.SYNOPSIS
    Stops running Rafiq daemon instances and unlocks status file.
#>

$LockPath = Join-Path $HOME ".claude\widget-status\_rafiq_daemon.lock"
if (Test-Path $LockPath) {
    Remove-Item -Path $LockPath -Force -ErrorAction SilentlyContinue
}

# Find pythonw processes running app.py or companion\daemon.py
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object {
    $_.CommandLine -match "app\.py" -or $_.CommandLine -match "companion\\daemon\.py"
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force
    Write-Host "[Stopped Rafiq process PID $($_.ProcessId)]" -ForegroundColor Yellow
}

Write-Host "[Rafiq 24/7 Daemon stopped.]" -ForegroundColor Green
