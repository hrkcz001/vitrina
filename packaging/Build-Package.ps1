#Requires -Version 5.1
[CmdletBinding()]
param([string]$OutputDirectory = (Join-Path (Split-Path $PSScriptRoot -Parent) 'dist'))
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$stage = Join-Path $OutputDirectory ('.package-' + [guid]::NewGuid().ToString('N'))
try {
    & (Join-Path $repo 'build.ps1') -OutputDirectory $stage
    $version = (Get-Content -LiteralPath (Join-Path $repo 'extension\manifest.json') -Raw | ConvertFrom-Json).version
    foreach ($file in @('vitrina.ps1', 'vitrina.cmd', 'vitrina.vbs')) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $stage }
    foreach ($file in @('LICENSE', 'README.md')) { Copy-Item -LiteralPath (Join-Path $repo $file) -Destination $stage }
    $archive = Join-Path $OutputDirectory "vitrina-$version-windows.zip"
    Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $archive -Force
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText($archive + '.sha256', $hash + '  ' + [IO.Path]::GetFileName($archive) + "`n", (New-Object Text.UTF8Encoding($false)))
    [pscustomobject]@{ Archive = $archive; Version = $version; SHA256 = $hash } | ConvertTo-Json
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
