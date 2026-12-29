$ErrorActionPreference = 'Stop'
$startupPath = [Environment]::GetFolderPath('Startup')
$shortcutPath = Join-Path $startupPath 'DJI Power Tray.lnk'
if (Test-Path -LiteralPath $shortcutPath) {
    Remove-Item -LiteralPath $shortcutPath
    Write-Host 'DJI Power Tray was removed from Windows startup.'
} else {
    Write-Host 'DJI Power Tray is not set to start with Windows.'
}

