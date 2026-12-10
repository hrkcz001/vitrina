#Requires -Version 5.1
# Pack extension/ into dist/vitrina.xpi without deleting unrelated output files.
# -Install performs the explicit policy-only deployment and requires Firefox to be closed.
[CmdletBinding()]
param(
    [switch]$Install,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist'),
    [string]$ScoopRoot
)
$ErrorActionPreference = 'Stop'
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
$out = Join-Path $OutputDirectory 'vitrina.xpi'
$srcDir = Join-Path $PSScriptRoot 'extension'
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$tmpZip = Join-Path $OutputDirectory ('vitrina-' + [guid]::NewGuid().ToString('N') + '.zip')
try {
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::Open($tmpZip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $files = Get-ChildItem -LiteralPath $srcDir -File -Recurse -Force | Where-Object { $_.Name -notlike '.hermes-tmp*' } | Sort-Object FullName
        foreach ($file in $files) {
            $entry = $file.FullName.Substring($srcDir.Length + 1).Replace('\', '/')
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $file.FullName, $entry, [IO.Compression.CompressionLevel]::Optimal) | Out-Null
        }
    } finally { $zip.Dispose() }
    Move-Item -LiteralPath $tmpZip -Destination $out -Force
} finally {
    if (Test-Path -LiteralPath $tmpZip) { Remove-Item -LiteralPath $tmpZip -Force }
}
Write-Host "Packed: $out ($((Get-Item -LiteralPath $out).Length) bytes)"
if ($Install) {
    & (Join-Path $PSScriptRoot 'packaging\vitrina.ps1') repair -ScoopRoot $ScoopRoot -PackagePath $out
}