#Requires -Version 5.1
# Generate an unpublished draft only. Publishing requires a verified release upload.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Archive,
    [Parameter(Mandatory = $true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'
$Archive = [IO.Path]::GetFullPath($Archive)
$filename = [IO.Path]::GetFileName($Archive)
if ($filename -notmatch '^vitrina-(\d+\.\d+\.\d+)-windows\.zip$') { throw 'Expected vitrina-X.Y.Z-windows.zip.' }
$version = $Matches[1]
$manifest = [ordered]@{
    version = $version
    description = 'Managed Vitrina interface for Firefox Developer Edition'
    homepage = 'https://github.com/hrkcz001/vitrina'
    license = 'Apache-2.0'
    depends = 'versions/firefox-developer'
    url = "https://github.com/hrkcz001/vitrina/releases/download/v$version-vitrina/$filename"
    hash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
    bin = 'vitrina.cmd'
    shortcuts = ,@('vitrina.vbs', 'Vitrina')
    post_install = @(
        '$root = Split-Path (Split-Path $persist_dir -Parent) -Parent',
        '$state = (& "$dir\vitrina.ps1" status -ScoopRoot $root) | ConvertFrom-Json',
        'if ($state.NeedsRepair) {',
        '    warn ''Vitrina deployment is explicit. Close Firefox Developer Edition, then run: vitrina repair''',
        '} else {',
        '    info ''Vitrina deployment is current. Inspect it with: vitrina status''',
        '}'
    )
    pre_uninstall = @(
        'if ($cmd -eq ''uninstall'') {',
        '    $root = Split-Path (Split-Path $persist_dir -Parent) -Parent',
        '    $receipt = Join-Path $root ''persist\firefox-developer\profile\vitrina-deployment-backup\original-files.json''',
        '    if (Test-Path -LiteralPath $receipt) { & "$dir\vitrina.ps1" remove -ScoopRoot $root | Out-Null }',
        '}'
    )
    notes = @(
        'Add the dependency bucket first if needed: scoop bucket add versions',
        'Run vitrina repair explicitly before first launch. It disables Firefox and Vitrina self-updates; update with Scoop.',
        'The Vitrina Start Menu shortcut is added alongside the Firefox dependency shortcuts.',
        'Close Firefox before deployment or uninstall. Run vitrina status to inspect pending repair.',
        'The existing Scoop Firefox profile is preserved on uninstall. No autostart is installed.'
    )
    checkver = @{ url = 'https://api.github.com/repos/hrkcz001/vitrina/releases'; regex = '"tag_name":\s*"v([\d.]+)-vitrina"' }
    autoupdate = @{ url = 'https://github.com/hrkcz001/vitrina/releases/download/v$version-vitrina/vitrina-$version-windows.zip' }
}
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
New-Item -ItemType Directory -Path (Split-Path $OutputPath -Parent) -Force | Out-Null
[IO.File]::WriteAllText($OutputPath, ($manifest | ConvertTo-Json -Depth 30) + "`n", (New-Object Text.UTF8Encoding($false)))
Write-Host "Draft only: $OutputPath"
