$ErrorActionPreference = 'Stop'
$appRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $appRoot '.venv\Scripts\pythonw.exe'
$scriptPath = Join-Path $appRoot 'start_app.py'

if (-not (Test-Path -LiteralPath $pythonw) -or -not (Test-Path -LiteralPath $scriptPath)) {
    throw 'Run install_and_run.bat first, then enable startup.'
}

$startupPath = [Environment]::GetFolderPath('Startup')
$shortcutPath = Join-Path $startupPath 'DJI Power Tray.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + $scriptPath + '"'
$shortcut.WorkingDirectory = $appRoot
$shortcut.Description = 'Show DJI Power 2000 status in the Windows taskbar'
$shortcut.Save()
Write-Host 'DJI Power Tray will start when you sign in to Windows.'

