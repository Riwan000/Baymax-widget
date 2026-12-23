<#
.SYNOPSIS
    Removes Rafiq from Windows Startup.
#>

$StartupDir = [System.IO.Path]::Combine($env:APPDATA, "Microsoft\Windows\Start Menu\Programs\Startup")
$VbsPath = Join-Path $StartupDir "RafiqCompanion.vbs"

if (Test-Path $VbsPath) {
    Remove-Item -Path $VbsPath -Force
    Write-Host "[Rafiq startup launcher removed from: $VbsPath]" -ForegroundColor Yellow
} else {
    Write-Host "[Rafiq was not found in Windows Startup.]" -ForegroundColor Gray
}
