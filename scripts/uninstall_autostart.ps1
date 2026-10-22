<#
.SYNOPSIS
    Removes Baymax from Windows Startup.
#>

$StartupDir = [System.IO.Path]::Combine($env:APPDATA, "Microsoft\Windows\Start Menu\Programs\Startup")
$VbsPath = Join-Path $StartupDir "BaymaxCompanion.vbs"

if (Test-Path $VbsPath) {
    Remove-Item -Path $VbsPath -Force
    Write-Host "[Baymax startup launcher removed from: $VbsPath]" -ForegroundColor Yellow
} else {
    Write-Host "[Baymax was not found in Windows Startup.]" -ForegroundColor Gray
}
