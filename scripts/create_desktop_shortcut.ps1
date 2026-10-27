<#
.SYNOPSIS
    Creates Desktop and Start Menu shortcuts for the Baymax Native Game Companion.
#>

$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$AppScript = Join-Path $ProjectRoot "ui\game_window.py"
$IconPath = Join-Path $ProjectRoot "companion\data\baymax.ico"

# Ensure icon is generated
if (-not (Test-Path $IconPath)) {
    Write-Host "Generating Baymax app icon..." -ForegroundColor Yellow
    & $PythonExe (Join-Path $ProjectRoot "companion\dashboard\icon.py")
}

$WshShell = New-Object -ComObject WScript.Shell

$DesktopPath = [Environment]::GetFolderPath("Desktop")
$StartMenuPrograms = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs"

$Locations = @(
    (Join-Path $DesktopPath "Baymax Companion.lnk"),
    (Join-Path $DesktopPath "Baymax Mission Control.lnk"),
    (Join-Path $StartMenuPrograms "Baymax Companion.lnk"),
    (Join-Path $StartMenuPrograms "Baymax Mission Control.lnk")
)

foreach ($ShortcutPath in $Locations) {
    try {
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = $PythonwExe
        $Shortcut.Arguments = "`"$AppScript`""
        $Shortcut.WorkingDirectory = $ProjectRoot
        $Shortcut.IconLocation = "$IconPath,0"
        $Shortcut.Description = "Baymax Game Companion - RPG Health & AI Assistant"
        $Shortcut.Save()
        Write-Host "Created shortcut: $ShortcutPath" -ForegroundColor Green
    }
    catch {
        Write-Warning "Could not create shortcut at $ShortcutPath : $_"
    }
}

Write-Host "`n[Baymax Game Companion shortcuts ready!]" -ForegroundColor Cyan
