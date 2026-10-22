<#
.SYNOPSIS
    Installs Baymax 24/7 Companion into Windows Startup for auto-boot on login.

.DESCRIPTION
    Creates a silent VBS launcher in %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
    so Baymax runs in the background on every Windows login with zero console windows.
#>

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$AppScript = Join-Path $ProjectRoot "app.py"

if (-not (Test-Path $PythonwExe)) {
    Write-Error "Virtual environment pythonw.exe not found at: $PythonwExe"
}

if (-not (Test-Path $AppScript)) {
    Write-Error "Widget script not found at: $AppScript"
}

$StartupDir = [System.IO.Path]::Combine($env:APPDATA, "Microsoft\Windows\Start Menu\Programs\Startup")
$VbsPath = Join-Path $StartupDir "BaymaxCompanion.vbs"

$VbsContent = @"
' Baymax 24/7 Companion Windows Startup Launcher
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "$ProjectRoot"
WshShell.Run """$PythonwExe"" ""$AppScript""", 0, False
"@

Set-Content -Path $VbsPath -Value $VbsContent -Encoding ASCII

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  BAYMAX 24/7 AUTO-START INSTALLED SUCCESSFULLY! " -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "Startup file created: $VbsPath"
Write-Host "• Baymax will automatically launch silently whenever you log in."
Write-Host "• Desktop avatar rests on your taskbar in recharge mode."
Write-Host "• Telegram bot (@riwa_baymax_bot) and health sensors stay active 24/7."
Write-Host ""
Write-Host "To start Baymax now, run:" -ForegroundColor Yellow
Write-Host "  powershell -File scripts\start_baymax.ps1" -ForegroundColor White
