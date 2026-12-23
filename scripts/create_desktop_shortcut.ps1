<#
.SYNOPSIS
    Creates Desktop, Start Menu, and Pinned Taskbar shortcuts for Rafiq Companion
    with full Windows AppUserModelID and multi-size Rafiq icon bindings.
#>

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$IconScript = Join-Path $ProjectRoot "companion\dashboard\icon.py"

Write-Host "Ensuring multi-size Rafiq icon and updating Windows shortcuts..." -ForegroundColor Yellow
& $PythonExe $IconScript --force --shortcuts

# Flush Windows Explorer shell icon cache so the taskbar refreshes immediately
$Ie4uinit = Join-Path $env:SystemRoot "System32\ie4uinit.exe"
if (Test-Path $Ie4uinit) {
    Start-Process -FilePath $Ie4uinit -ArgumentList "-show" -NoNewWindow -Wait
}

Write-Host "`n[Rafiq Companion shortcuts & taskbar icon ready!]" -ForegroundColor Cyan
