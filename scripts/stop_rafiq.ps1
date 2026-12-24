<#
.SYNOPSIS
    Stops running Rafiq daemon instances and unlocks status file.
#>

$LockPath = Join-Path $HOME ".claude\widget-status\_rafiq_daemon.lock"
if (Test-Path $LockPath) {
    Remove-Item -Path $LockPath -Force -ErrorAction SilentlyContinue
}

# The keeper starts the widget again unless Rafiq is switched off. This is the
# same mark the Console's switch leaves.
Set-Content -Path (Join-Path $HOME ".claude\widget-status\_off") -Value "Rafiq was stopped by stop_rafiq.ps1."

# Find pythonw processes running app.py, keeper.py or companion\daemon.py
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object {
    $_.CommandLine -match "\\(app|keeper)\.py" -or $_.CommandLine -match "companion\\daemon\.py"
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force
    Write-Host "[Stopped Rafiq process PID $($_.ProcessId)]" -ForegroundColor Yellow
}

Write-Host "[Rafiq 24/7 Daemon stopped.]" -ForegroundColor Green
