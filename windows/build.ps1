param(
    [string]$MakeNSIS = "$([Environment]::GetFolderPath('ProgramFilesX86'))\NSIS\makensis.exe",
    [string]$OutDir = (Join-Path $PSScriptRoot '..\dist'),
    [switch]$Screenshots,
    [switch]$AppOnly
)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
$OutDir = [IO.Path]::GetFullPath($OutDir)
$assets = Join-Path $OutDir 'artwork'
[IO.Directory]::CreateDirectory($assets) | Out-Null
Push-Location -LiteralPath $PSScriptRoot
try {
    $common = @('/nologo', '/optimize+', '/platform:anycpu', '/codepage:65001',
        '/win32manifest:app.manifest', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll',
        '/r:System.Web.Extensions.dll', '/r:System.Security.dll',
        'Battery.cs', 'Settings.cs', 'Cloud.cs', 'Station.cs', 'Windows.cs', 'Login.cs')
    $renderer = Join-Path $assets 'Artwork.exe'
    & $compiler "/out:$renderer" /target:exe @common Artwork.cs
    if ($LASTEXITCODE -ne 0) { throw 'Artwork compilation failed.' }
    if ($Screenshots) { & $renderer $assets (Join-Path $assets 'screenshots') }
    else { & $renderer $assets }
    if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed.' }
    $app = Join-Path $OutDir 'DJI-Power-Tray.exe'
    & $compiler "/out:$app" /target:winexe "/win32icon:$assets\Battery.ico" @common Tray.cs
    if ($LASTEXITCODE -ne 0) { throw 'App compilation failed.' }
    if (-not $AppOnly) {
        & $MakeNSIS /V2 /INPUTCHARSET UTF8 "/DOUTDIR=$OutDir" 'Setup.nsi'
        if ($LASTEXITCODE -ne 0) { throw 'NSIS compilation failed.' }
    }
    Get-ChildItem -LiteralPath $OutDir -Filter '*.exe' | Select-Object Name, Length
}
finally { Pop-Location }
