#Requires -Version 5.1
[CmdletBinding()]
param([string]$Case = '*')
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -eq 'Core') {
    # This suite tests Windows PowerShell 5.1 deployment; Core cannot compile its fixture executables.
    $windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $previousModulePath = $env:PSModulePath
    try {
        # Do not let Core modules shadow built-ins in cmd/VBS-launched Windows PowerShell children.
        $env:PSModulePath = Join-Path (Split-Path $windowsPowerShell -Parent) 'Modules'
        Write-Host 'Delegating packaging fixtures from PowerShell Core to Windows PowerShell 5.1.'
        & $windowsPowerShell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $PSCommandPath -Case $Case
        $code = $LASTEXITCODE
    } finally {
        $env:PSModulePath = $previousModulePath
    }
    exit $code
}
$repo = Split-Path $PSScriptRoot -Parent
$scratch = Join-Path $env:LOCALAPPDATA 'hermes\cache\scratch'
$work = Join-Path $scratch ('vitrina-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)
function Write-Text($Path, $Text) {
    New-Item -ItemType Directory -Path (Split-Path $Path -Parent) -Force | Out-Null
    [IO.File]::WriteAllText($Path, $Text, $utf8)
}
function Assert($Condition, $Message) { if (-not $Condition) { throw $Message } }
function Invoke-PowerShell($Script, $Arguments = @(), [switch]$AllowFailure) {
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $lines = & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Script @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    $text = ($lines | ForEach-Object { $_.ToString() }) -join "`n"
    if ($code -ne 0 -and -not $AllowFailure) { throw "Command failed ($code): $text" }
    return [pscustomobject]@{ Code = $code; Text = $text }
}
function New-FirefoxFixture {
    $root = Join-Path $work ([guid]::NewGuid().ToString('N') + ' custom scoop')
    $browser = Join-Path $root 'apps\firefox-developer\current\firefox.exe'
    Write-Text $browser 'Fixture browser; never execute.'
    $profile = Join-Path $root 'persist\firefox-developer\profile'
    Write-Text (Join-Path $profile 'bookmarks.fixture') 'Do not modify existing profile data.'
    $package = Join-Path $root 'apps\vitrina\current\vitrina.xpi'
    Write-Text $package 'Fixture Vitrina package version one.'
    return [pscustomobject]@{ Root = $root; Profile = $profile; Package = $package; Browser = $browser }
}
function Add-FixtureBrowser($Path) {
    Remove-Item -LiteralPath $Path -Force
    $type = 'FixtureBrowser' + [guid]::NewGuid().ToString('N')
    Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Threading;
public static class $type {
    public static void Main(string[] args) {
        File.WriteAllLines(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "fixture-arguments.txt"), args);
        if (Array.IndexOf(args, "--hold") >= 0) Thread.Sleep(30000);
    }
}
"@ -OutputAssembly $Path -OutputType ConsoleApplication
}
$launcher = Join-Path $repo 'packaging\vitrina.ps1'
$tests = [ordered]@{}
$tests['status-read-only'] = {
    Assert (Test-Path $launcher) 'The portable Vitrina launcher is missing.'
    $fixture = New-FirefoxFixture
    $before = @(Get-ChildItem $fixture.Root -Recurse -File | ForEach-Object { $_.FullName }) -join "`n"
    $result = Invoke-PowerShell $launcher @('status', '-ScoopRoot', $fixture.Root)
    $status = $result.Text | ConvertFrom-Json
    Assert ($status.Profile -eq $fixture.Profile) 'Status must resolve the existing Scoop-persisted profile.'
    Assert ($status.Browser -eq $fixture.Browser) 'Status must resolve the stable Firefox current path.'
    Assert ($status.NeedsRepair -eq $true) 'A missing Vitrina install must require repair.'
    $after = @(Get-ChildItem $fixture.Root -Recurse -File | ForEach-Object { $_.FullName }) -join "`n"
    Assert ($before -eq $after) 'Status must be read-only.'
}
$tests['repair-replaces-preferences'] = {
    $fixture = New-FirefoxFixture
    $userJs = Join-Path $fixture.Profile 'user.js'
    Write-Text $userJs @'
// Keep this comment mentioning xpinstall.signatures.required.
user_pref("browser.startup.page", 3);
user_pref("xpinstall.signatures.required", true);
user_pref("extensions.experiments.enabled", false);
user_pref("xpinstall.signatures.required", true);
'@
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $text = Get-Content $userJs -Raw
    Assert ($text.Contains('user_pref("xpinstall.signatures.required", false);')) 'Repair must replace an existing signature preference.'
    Assert ($text.Contains('user_pref("extensions.experiments.enabled", true);')) 'Repair must replace an existing experiments preference.'
    Assert (([regex]::Matches($text, '(?m)^user_pref\("xpinstall.signatures.required"')).Count -eq 1) 'Repair must eliminate duplicate managed assignments.'
    Assert ($text.Contains('// Keep this comment') -and $text.Contains('user_pref("browser.startup.page", 3);')) 'Repair must preserve unrelated preferences and comments.'
    Assert ($text -notmatch 'extensions.autoDisableScopes|extensions.enabledScopes') 'Repair must not globally permit sideloaded extensions.'
}
$tests['repair-merges-durable-policies'] = {
    $fixture = New-FirefoxFixture
    $policy = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    Write-Text $policy '{"customMetadata":"keep","policies":{"DisableTelemetry":true,"Preferences":{"example.unrelated":{"Value":7,"Status":"default"}},"ExtensionSettings":{"other@example":{"installation_mode":"allowed"}}}}'
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $document = Get-Content $policy -Raw | ConvertFrom-Json
    Assert ($document.policies.DisableAppUpdate -eq $true) 'Firefox self-updates must be disabled by enterprise policy.'
    Assert ($document.customMetadata -eq 'keep' -and $document.policies.DisableTelemetry -eq $true) 'Unrelated policy keys must survive.'
    Assert ($document.policies.Preferences.'example.unrelated'.Value -eq 7) 'Unrelated preference policies must survive.'
    Assert ($document.policies.Preferences.'xpinstall.signatures.required'.Value -eq $false) 'Signature policy must be false.'
    Assert ($document.policies.Preferences.'extensions.experiments.enabled'.Value -eq $true) 'Experiment policy must be true.'
    Assert ($document.policies.ExtensionSettings.'other@example'.installation_mode -eq 'allowed') 'Other extension rules must survive.'
    $rule = $document.policies.ExtensionSettings.'vitrina@local'
    Assert ($rule.installation_mode -eq 'force_installed') 'Only Vitrina must be explicitly force-installed.'
    Assert ($rule.install_url -eq ([uri]$fixture.Package).AbsoluteUri) 'Force-install must use the local stable Scoop package URI.'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    Assert ((Get-Content $active -Raw) -eq (Get-Content $policy -Raw)) 'Active and persistent distribution policy must agree.'
}
$tests['repair-backs-up-only-deployment-files-once'] = {
    $fixture = New-FirefoxFixture
    $paths = [ordered]@{
        'user.js' = (Join-Path $fixture.Profile 'user.js')
        'policies-persisted.json' = (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json')
        'policies-active.json' = (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
    }
    Write-Text $paths['user.js'] 'user_pref("owner.preference", 7);'
    Write-Text $paths['policies-persisted.json'] '{"policies":{"DisableTelemetry":true}}'
    Write-Text $paths['policies-active.json'] '{"ownerMetadata":"active","policies":{}}'
    $original = @{}
    foreach ($name in $paths.Keys) { $original[$name] = (Get-FileHash $paths[$name]).Hash }
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $backup = Join-Path $fixture.Profile 'vitrina-deployment-backup'
    foreach ($name in $paths.Keys) {
        Assert (Test-Path (Join-Path $backup $name)) "Explicit repair must back up $name before replacing it."
        Assert ((Get-FileHash (Join-Path $backup $name)).Hash -eq $original[$name]) "Backup must preserve exact original $name bytes."
    }
    Write-Text $paths['user.js'] 'user_pref("owner.preference", 8);'
    Write-Text $fixture.Package 'Updated package bytes.'
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    foreach ($name in $paths.Keys) { Assert ((Get-FileHash (Join-Path $backup $name)).Hash -eq $original[$name]) 'Repeated repair must preserve the first backup.' }
    Assert (-not (Test-Path (Join-Path $backup 'bookmarks.fixture'))) 'Do not invent broad user-data backups.'
    Assert ((Get-ChildItem $backup -File).Count -eq 4) 'Backup must contain only three deployment files and the original existence receipt.'
}
$tests['repair-refuses-locked-profile'] = {
    $fixture = New-FirefoxFixture
    $path = Join-Path $fixture.Profile 'parent.lock'
    $stream = [IO.File]::Open($path, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root) -AllowFailure
        Assert ($result.Code -ne 0 -and $result.Text -match 'Close Firefox') 'A locked Firefox profile must block repair clearly.'
        Assert (-not (Test-Path (Join-Path $fixture.Profile 'user.js'))) 'Locked-profile repair must not mutate preferences.'
        Assert (-not (Test-Path (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'))) 'Locked-profile repair must not mutate policies.'
    } finally { $stream.Dispose() }
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    Assert ($result.Code -eq 0) 'A stale unlocked parent.lock must not block repair.'
}
$tests['repair-preserves-locked-manual-xpi'] = {
    $fixture = New-FirefoxFixture
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    Write-Text $target 'Original locked extension.'
    $stream = [IO.File]::Open($target, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
        Assert (Test-Path (Join-Path $fixture.Profile 'user.js')) 'Policy-only repair must still configure preferences when a manual XPI is read-locked.'
        Assert (Test-Path (Join-Path $fixture.Root 'persist\firefox-developer\distribution')) 'Policy-only repair must still configure policy when a manual XPI is read-locked.'
        Assert ((Get-Content $target -Raw) -eq 'Original locked extension.') 'A locked XPI must be preserved.'
    } finally { $stream.Dispose() }
}
$tests['repair-uses-policy-only-stable-source'] = {
    $fixture = New-FirefoxFixture
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    Write-Text (Join-Path $fixture.Profile 'startupCache\keep.fixture') 'Old cache.'
    Write-Text (Join-Path $fixture.Profile 'addonStartup.json.lz4') 'Old addon cache.'
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    Assert (-not (Test-Path $target)) 'Repair must not deploy an XPI into the existing profile.'
    Assert (Test-Path (Join-Path $fixture.Profile 'startupCache\keep.fixture')) 'Policy-only repair must not discard startup cache.'
    Assert (Test-Path (Join-Path $fixture.Profile 'addonStartup.json.lz4')) 'Policy-only repair must not discard addon startup cache.'
    Assert ((Get-FileHash $fixture.Package).Hash -eq (Get-FileHash $fixture.Package).Hash) 'The stable package source must remain available.'
    Assert ((Get-Content (Join-Path $fixture.Profile 'bookmarks.fixture') -Raw) -eq 'Do not modify existing profile data.') 'Existing profile data must survive.'
}
$tests['policy-only-repair-does-not-precopy-xpi'] = {
    $fixture = New-FirefoxFixture
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    $extensionsJson = Join-Path $fixture.Profile 'extensions.json'
    Write-Text $extensionsJson '{"owner":"Firefox","addons":[{"id":"other@example","userDisabled":true}]}'
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    Assert (-not (Test-Path $target)) 'Policy-only repair must not sideload an XPI into the profile before Firefox starts.'
    Assert (Test-Path $fixture.Package) 'Policy-only repair must retain the stable package source.'
    Assert ((Get-Content $extensionsJson -Raw) -eq '{"owner":"Firefox","addons":[{"id":"other@example","userDisabled":true}]}') 'Repair must not edit extensions.json manually.'
    $policy = Get-Content (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') -Raw | ConvertFrom-Json
    $state = $result.Text | ConvertFrom-Json
    Assert ($state.DeploymentMode -eq 'policy-only') 'Repair must report policy-only deployment.'
    Assert ($state.StableSourceUri -eq ([uri]$fixture.Package).AbsoluteUri) 'Repair must report the stable package source.'
    Assert ($state.RuntimeVerified -eq $false) 'Repair must not claim runtime activation from filesystem state.'
    Assert ($policy.policies.ExtensionSettings.'vitrina@local'.install_url -eq ([uri]$fixture.Package).AbsoluteUri) 'Policy-only repair must point Firefox at the stable package.'
}
$tests['build-install-replaces-preferences'] = {
    $fixture = New-FirefoxFixture
    $userJs = Join-Path $fixture.Profile 'user.js'
    Write-Text $userJs 'user_pref("xpinstall.signatures.required", true);'
    $result = Invoke-PowerShell (Join-Path $repo 'build.ps1') @('-Install', '-ScoopRoot', $fixture.Root, '-OutputDirectory', (Join-Path $work 'install build'))
    Assert ((Get-Content $userJs -Raw).Contains('user_pref("xpinstall.signatures.required", false);')) 'Build -Install must use replacement, not append-if-absent.'
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'))) 'Build -Install must use policy-only deployment.'
}
$tests['launch-requires-explicit-deployment'] = {
    $fixture = New-FirefoxFixture
    Add-FixtureBrowser $fixture.Browser
    $result = Invoke-PowerShell $launcher @('launch', '-ScoopRoot', $fixture.Root) -AllowFailure
    Assert ($result.Code -ne 0 -and $result.Text -match 'vitrina repair') 'Launch must require explicit repair instead of weakening browser preferences.'
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'user.js'))) 'Launch must not write security preferences.'
    Assert (-not (Test-Path (Join-Path $fixture.Root 'persist\firefox-developer\distribution'))) 'Launch must not write browser policies.'
    Assert (-not (Test-Path (Join-Path (Split-Path $fixture.Browser -Parent) 'fixture-arguments.txt'))) 'An undeployed launch must not start Firefox.'
}
$tests['launch-selects-persisted-profile'] = {
    $fixture = New-FirefoxFixture
    Add-FixtureBrowser $fixture.Browser
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $result = Invoke-PowerShell $launcher @('launch', '-ScoopRoot', $fixture.Root)
    $arguments = Join-Path (Split-Path $fixture.Browser -Parent) 'fixture-arguments.txt'
    $deadline = [datetime]::UtcNow.AddSeconds(10)
    while (-not (Test-Path $arguments) -and [datetime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 100 }
    Assert (Test-Path $arguments) 'Launch must start the stable Firefox executable.'
    $arguments = @(Get-Content $arguments)
    Assert ($arguments.Count -eq 3 -and $arguments[0] -eq '-no-remote' -and $arguments[1] -eq '-profile' -and $arguments[2] -eq $fixture.Profile) 'Launch must select exactly the existing persisted profile, including spaces.'
}
$tests['repair-refuses-running-browser'] = {
    $fixture = New-FirefoxFixture
    Add-FixtureBrowser $fixture.Browser
    $process = Start-Process -FilePath $fixture.Browser -ArgumentList '--hold' -PassThru
    try {
        $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root) -AllowFailure
        Assert ($result.Code -ne 0 -and $result.Text -match 'Close Firefox') 'A running dependency browser must block all repair writes.'
        Assert (-not (Test-Path (Join-Path $fixture.Profile 'user.js'))) 'A browser using another profile must still block distribution edits.'
    } finally { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue; $process.WaitForExit() }
}
$tests['repair-missing-package-is-nonmutating'] = {
    $fixture = New-FirefoxFixture
    Remove-Item $fixture.Package -Force
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root) -AllowFailure
    Assert ($result.Code -ne 0 -and $result.Text -match 'package is missing') 'Missing package must fail clearly.'
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'user.js'))) 'Missing-package failure must precede preference mutation.'
    Assert (-not (Test-Path (Join-Path $fixture.Root 'persist\firefox-developer\distribution'))) 'Missing-package failure must precede policy mutation.'
}
$tests['package-root-payload'] = {
    $script = Join-Path $repo 'packaging\Build-Package.ps1'
    Assert (Test-Path $script) 'The release package builder is missing.'
    $output = Join-Path $work 'release output'
    $result = Invoke-PowerShell $script @('-OutputDirectory', $output)
    $version = (Get-Content (Join-Path $repo 'extension\manifest.json') -Raw | ConvertFrom-Json).version
    $archive = Join-Path $output "vitrina-$version-windows.zip"
    Assert (Test-Path $archive) 'Release must have a versioned ZIP archive.'
    $unpacked = Join-Path $work 'unpacked release'
    Expand-Archive -LiteralPath $archive -DestinationPath $unpacked
    foreach ($file in @('vitrina.xpi', 'vitrina.ps1', 'vitrina.cmd', 'vitrina.vbs', 'LICENSE', 'README.md')) {
        Assert (Test-Path (Join-Path $unpacked $file)) "Missing package-root file: $file"
    }
    $fixture = New-FirefoxFixture
    $directory = Split-Path $fixture.Package -Parent
    Copy-Item (Join-Path $unpacked '*') $directory -Force
    $result = Invoke-PowerShell (Join-Path $directory 'vitrina.ps1') @('repair')
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi')) ) 'An installed package must use policy-only deployment.'
    $lines = & (Join-Path $directory 'vitrina.cmd') status
    Assert ($LASTEXITCODE -eq 0) 'The cmd shim entry point must work.'
    $status = ($lines -join "`n") | ConvertFrom-Json
    Assert ($status.ScoopRoot -eq $fixture.Root) 'The cmd entry point must select its own Scoop root.'
    Add-FixtureBrowser $fixture.Browser
    $lines = & cscript.exe //nologo (Join-Path $directory 'vitrina.vbs') 2>&1
    Assert ($LASTEXITCODE -eq 0) 'The GUI script entry point must start successfully.'
    $argumentsPath = Join-Path (Split-Path $fixture.Browser -Parent) 'fixture-arguments.txt'
    $deadline = [datetime]::UtcNow.AddSeconds(10)
    while (-not (Test-Path $argumentsPath) -and [datetime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 100 }
    Assert (Test-Path $argumentsPath) 'The GUI script must start its own dependency browser.'
    Assert (@(Get-Content $argumentsPath)[2] -eq $fixture.Profile) 'The GUI script must use the same existing profile as the CLI.'
}
$tests['status-detects-policy-drift-and-pending-repair'] = {
    $fixture = New-FirefoxFixture
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $status = (Invoke-PowerShell $launcher @('status', '-ScoopRoot', $fixture.Root)).Text | ConvertFrom-Json
    Assert (-not $status.NeedsRepair) 'A repaired installation must report ready.'
    $policy = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    Write-Text $policy '{"policies":{"DisableAppUpdate":false}}'
    $status = (Invoke-PowerShell $launcher @('status', '-ScoopRoot', $fixture.Root)).Text | ConvertFrom-Json
    Assert ($status.NeedsRepair -and -not $status.PolicyReady) 'Matching XPI hashes must not hide policy drift.'
    $stream = [IO.File]::Open((Join-Path $fixture.Profile 'parent.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        $status = (Invoke-PowerShell $launcher @('status', '-ScoopRoot', $fixture.Root)).Text | ConvertFrom-Json
        Assert ($status.ProfileLocked -and $status.PendingRepair) 'Status must report pending repair while profile is locked.'
        Assert ((Get-Content $policy -Raw) -eq '{"policies":{"DisableAppUpdate":false}}') 'Status must not repair policy drift.'
    } finally { $stream.Dispose() }
}
$tests['policy-pins-extension-updates'] = {
    $fixture = New-FirefoxFixture
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $policy = Get-Content (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') -Raw | ConvertFrom-Json
    Assert ($policy.policies.ExtensionSettings.'vitrina@local'.updates_disabled -eq $true) 'Only Scoop may update the managed Vitrina extension.'
}
$tests['remove-without-deployment-is-read-only'] = {
    $fixture = New-FirefoxFixture
    Write-Text (Join-Path $fixture.Profile 'user.js') 'user_pref("owner.preference", 8);'
    Write-Text (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi') 'Existing manual Vitrina installation is not owned by Scoop.'
    Write-Text (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') '{"policies":{"DisableAppUpdate":false}}'
    function Get-RemovalSnapshot {
        @(Get-ChildItem $fixture.Profile, (Join-Path $fixture.Root 'persist\firefox-developer\distribution') -Recurse -File | Sort-Object FullName | ForEach-Object { $_.FullName + ':' + (Get-FileHash $_.FullName).Hash }) -join "`n"
    }
    $before = Get-RemovalSnapshot
    $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
    Assert ((Get-RemovalSnapshot) -ceq $before) 'Removing an undeployed Scoop package must leave the existing manual installation, preferences and policies untouched.'
}
$tests['remove-preserves-profile-and-other-policies'] = {
    $fixture = New-FirefoxFixture
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'))) 'Remove must not create a profile XPI during policy-only deployment.'
    $policy = Get-Content (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') -Raw | ConvertFrom-Json
    Assert (-not $policy.policies.ExtensionSettings.'vitrina@local') 'Remove must detach the managed extension policy.'
    Assert ($policy.policies.DisableAppUpdate -eq $true) 'Remove must keep Firefox self-updates disabled.'
    Assert ((Get-Content (Join-Path $fixture.Profile 'bookmarks.fixture') -Raw) -eq 'Do not modify existing profile data.') 'Uninstall must preserve the existing Firefox profile.'
}
$tests['remove-preserves-unrelated-fields-inside-managed-policy-rule'] = {
    $fixture = New-FirefoxFixture
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $paths = [ordered]@{
        persisted = (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json')
        active = (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
    }
    $expected = @{}
    foreach ($name in $paths.Keys) {
        $document = Get-Content $paths[$name] -Raw | ConvertFrom-Json
        $rule = $document.policies.ExtensionSettings.'vitrina@local'
        $rule | Add-Member -NotePropertyName default_area -NotePropertyValue 'navbar'
        $rule | Add-Member -NotePropertyName owner_note -NotePropertyValue "keep-$name"
        $document.policies | Add-Member -NotePropertyName DisableTelemetry -NotePropertyValue ($name -eq 'persisted')
        $document.policies.ExtensionSettings | Add-Member -NotePropertyName 'other@example' -NotePropertyValue ([pscustomobject]@{ installation_mode = 'allowed' })
        Write-Text $paths[$name] ($document | ConvertTo-Json -Depth 50)
        foreach ($field in @('installation_mode', 'install_url', 'updates_disabled')) { $rule.PSObject.Properties.Remove($field) }
        $expected[$name] = $document | ConvertTo-Json -Depth 50 -Compress
    }
    $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
    Assert (($result.Text | ConvertFrom-Json).Removed -eq $true) 'Removal must detach owned policy fields even when unrelated fields remain.'
    foreach ($name in $paths.Keys) {
        $document = Get-Content $paths[$name] -Raw | ConvertFrom-Json
        $rule = $document.policies.ExtensionSettings.'vitrina@local'
        Assert ($rule.default_area -eq 'navbar' -and $rule.owner_note -eq "keep-$name") "Removal must preserve unrelated per-addon fields in the $name policy."
        foreach ($field in @('installation_mode', 'install_url', 'updates_disabled')) {
            Assert (-not $rule.PSObject.Properties[$field]) "Removal must detach the owned $field field in the $name policy."
        }
        Assert (($document | ConvertTo-Json -Depth 50 -Compress) -ceq $expected[$name]) "Removal must preserve every remaining field in the $name policy without merging the two files."
    }
}
$tests['remove-deletes-only-browser-verified-managed-xpi'] = {
    $fixture = New-FirefoxFixture
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    Write-Text $target 'Firefox-installed managed payload.'
    $metadata = @{ addons = @(@{
        id = 'vitrina@local'; path = $target; sourceURI = ([uri]$fixture.Package).AbsoluteUri
        installTelemetryInfo = @{ source = 'enterprise-policy' }
    }) } | ConvertTo-Json -Depth 10
    $metadataPath = Join-Path $fixture.Profile 'extensions.json'
    Write-Text $metadataPath $metadata
    $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
    Assert (-not (Test-Path $target)) 'Remove must delete the exact Firefox-installed managed XPI, not only detach policy.'
    Assert ((Get-Content $metadataPath -Raw) -ceq $metadata) 'Remove must not edit browser-owned extension metadata.'
}
$tests['remove-preserves-manual-xpi-even-with-managed-policy'] = {
    $fixture = New-FirefoxFixture
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    Write-Text $target 'Owner manual package.'
    Write-Text (Join-Path $fixture.Profile 'extensions.json') (@{ addons = @(@{
        id = 'vitrina@local'; path = $target; sourceURI = 'file:///C:/owner/vitrina.xpi'
        installTelemetryInfo = @{ source = 'file-url' }
    }) } | ConvertTo-Json -Depth 10)
    $null = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
    Assert ((Get-Content $target -Raw) -ceq 'Owner manual package.') 'Removal must preserve a manual XPI not adopted by Firefox policy.'
}
$tests['remove-preserves-xpi-with-malformed-metadata-strings'] = {
    foreach ($field in @('sourceURI', 'id', 'path')) {
        foreach ($shape in @('mixed', 'single', 'empty', 'null', 'boolean', 'number', 'object', 'empty-string', 'foreign-string')) {
            $fixture = New-FirefoxFixture
            $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
            $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
            $metadataPath = Join-Path $fixture.Profile 'extensions.json'
            Write-Text $target 'Payload whose exact managed origin is unproven.'
            $addon = [pscustomobject]@{
                id = 'vitrina@local'; path = $target; sourceURI = ([uri]$fixture.Package).AbsoluteUri
            }
            $owned = $addon.$field
            $foreign = @{
                id = 'owner@example'
                path = (Join-Path $fixture.Profile 'extensions\owner@example.xpi')
                sourceURI = 'file:///C:/owner/vitrina.xpi'
            }
            switch ($shape) {
                mixed { $addon.$field = @($foreign[$field], $owned) }
                single { $addon.$field = @($owned) }
                empty { $addon.$field = @() }
                null { $addon.$field = $null }
                boolean { $addon.$field = $true }
                number { $addon.$field = 7 }
                object { $addon.$field = [pscustomobject]@{ value = $owned } }
                empty-string { $addon.$field = '' }
                foreign-string { $addon.$field = $foreign[$field] }
            }
            Write-Text $metadataPath (@{ addons = @($addon) } | ConvertTo-Json -Depth 10)
            $beforeTarget = (Get-FileHash $target).Hash
            $beforeMetadata = (Get-FileHash $metadataPath).Hash
            $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root)
            Assert (($result.Text | ConvertFrom-Json).Removed -eq $true) "Unproven $field $shape metadata must not prevent removal of the separately owned policy."
            Assert (Test-Path -LiteralPath $target -PathType Leaf) "Removal must preserve the XPI when metadata $field is $shape, not prove ownership through coercion."
            Assert ((Get-FileHash $target).Hash -eq $beforeTarget) "Removal must preserve exact XPI bytes for metadata $field $shape."
            Assert ((Get-FileHash $metadataPath).Hash -eq $beforeMetadata) "Removal must never modify Firefox metadata for $field $shape."
            foreach ($policyPath in @(
                (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'),
                (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
            )) {
                $document = Get-Content $policyPath -Raw | ConvertFrom-Json
                Assert (-not $document.policies.ExtensionSettings.PSObject.Properties['vitrina@local']) "The owned policy must still be detached for metadata $field $shape."
            }
        }
    }
}
$tests['remove-rolls-back-policies-if-managed-xpi-is-locked'] = {
    $fixture = New-FirefoxFixture
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
    Write-Text $target 'Locked managed package.'
    Write-Text (Join-Path $fixture.Profile 'extensions.json') (@{ addons = @(@{
        id = 'vitrina@local'; path = $target; sourceURI = ([uri]$fixture.Package).AbsoluteUri
        installTelemetryInfo = @{ source = 'enterprise-policy' }
    }) } | ConvertTo-Json -Depth 10)
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    $beforeDurable = (Get-FileHash $durable).Hash
    $beforeActive = (Get-FileHash $active).Hash
    $stream = [IO.File]::Open($target, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root) -AllowFailure
        Assert ($result.Code -ne 0) 'A locked owned XPI must abort removal rather than claim success.'
    } finally { $stream.Dispose() }
    Assert ((Get-FileHash $durable).Hash -eq $beforeDurable -and (Get-FileHash $active).Hash -eq $beforeActive) 'Failed XPI removal must restore both policy files exactly.'
    Assert ((Get-Content $target -Raw) -ceq 'Locked managed package.') 'Failed removal must retain the original XPI.'
}
$tests['draft-manifest-uses-real-package'] = {
    $builder = Join-Path $repo 'packaging\Build-Manifest.ps1'
    Assert (Test-Path $builder) 'The draft manifest generator is missing.'
    $output = Join-Path $work 'manifest output'
    $result = Invoke-PowerShell (Join-Path $repo 'packaging\Build-Package.ps1') @('-OutputDirectory', $output)
    $archive = (Get-ChildItem $output -Filter '*.zip').FullName
    $manifestPath = Join-Path $output 'vitrina.json'
    $result = Invoke-PowerShell $builder @('-Archive', $archive, '-OutputPath', $manifestPath)
    $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
    Assert ($manifest.depends -eq 'versions/firefox-developer') 'The manifest must depend on the existing versions bucket.'
    Assert ($manifest.hash -eq (Get-FileHash $archive).Hash.ToLowerInvariant()) 'Draft hash must match a real built artifact.'
    Assert ($manifest.url -eq "https://github.com/hrkcz001/vitrina/releases/download/v$($manifest.version)-vitrina/vitrina-$($manifest.version)-windows.zip") 'Release URL must reuse canonical GitHub hosting.'
    Assert (-not $manifest.persist) 'Vitrina must reuse dependency-owned profile instead of creating duplicate persisted data.'
    Assert ($manifest.bin -eq 'vitrina.cmd') 'The manifest must expose the CLI.'
    Assert ($manifest.shortcuts[0][0] -eq 'vitrina.vbs') 'The manifest must expose a console-free GUI launcher.'
}
$tests['plain-install-and-upgrade-are-read-only'] = {
    $fixture = New-FirefoxFixture
    $directory = Split-Path $fixture.Package -Parent
    Copy-Item (Join-Path $repo 'packaging\vitrina.ps1') $directory
    Write-Text (Join-Path $fixture.Profile 'user.js') 'user_pref("xpinstall.signatures.required", true);'
    Write-Text (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi') 'Existing user-managed extension.'
    Write-Text (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') '{"policies":{"DisableAppUpdate":false}}'
    Write-Text (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json') '{"policies":{"DisableTelemetry":true}}'
    $archive = Join-Path $work 'vitrina-0.0.1-windows.zip'
    Write-Text $archive 'Manifest hook fixture; no extraction is needed.'
    $manifestPath = Join-Path $work 'read-only-manifest.json'
    $null = Invoke-PowerShell (Join-Path $repo 'packaging\Build-Manifest.ps1') @('-Archive', $archive, '-OutputPath', $manifestPath)
    $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
    function Snapshot-Browser {
        @(Get-ChildItem (Join-Path $fixture.Root 'persist\firefox-developer'), (Join-Path $fixture.Root 'apps\firefox-developer') -Recurse -File | Sort-Object FullName | ForEach-Object { $_.FullName + ':' + (Get-FileHash $_.FullName).Hash }) -join "`n"
    }
    $before = Snapshot-Browser
    $dir = $directory
    $persist_dir = Join-Path $fixture.Root 'persist\vitrina'
    function warn($Message) { Write-Host $Message }
    foreach ($cmd in @('install', 'update')) {
        Write-Text $fixture.Package ("New package bytes for $cmd")
        $output = & ([scriptblock]::Create($manifest.post_install -join "`n")) 6>&1
        Assert ((Snapshot-Browser) -ceq $before) "Plain Scoop $cmd must not mutate profile, security preferences or browser policies."
        Assert (($output -join "`n") -match 'vitrina repair') 'The hook must explain explicit deployment.'
    }
}
$tests['uninstall-without-deployment-preserves-browser'] = {
    $fixture = New-FirefoxFixture
    $directory = Split-Path $fixture.Package -Parent
    Copy-Item (Join-Path $repo 'packaging\vitrina.ps1') $directory
    Write-Text (Join-Path $fixture.Profile 'extensions\vitrina@local.xpi') 'Manually installed extension.'
    Write-Text (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') '{"policies":{"DisableTelemetry":true}}'
    $archive = Join-Path $work 'vitrina-0.0.1-windows.zip'
    Write-Text $archive 'Hook fixture.'
    $manifestPath = Join-Path $work 'uninstall-manifest.json'
    $null = Invoke-PowerShell (Join-Path $repo 'packaging\Build-Manifest.ps1') @('-Archive', $archive, '-OutputPath', $manifestPath)
    $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
    $before = @(Get-ChildItem (Join-Path $fixture.Root 'persist\firefox-developer') -Recurse -File | Sort-Object FullName | ForEach-Object { $_.FullName + ':' + (Get-FileHash $_.FullName).Hash }) -join "`n"
    $dir = $directory; $persist_dir = Join-Path $fixture.Root 'persist\vitrina'; $cmd = 'uninstall'
    & ([scriptblock]::Create($manifest.pre_uninstall -join "`n"))
    $after = @(Get-ChildItem (Join-Path $fixture.Root 'persist\firefox-developer') -Recurse -File | Sort-Object FullName | ForEach-Object { $_.FullName + ':' + (Get-FileHash $_.FullName).Hash }) -join "`n"
    Assert ($before -ceq $after) 'Uninstall without explicit deployment must not remove a manual XPI or mutate policies.'
}
$tests['development-install-keeps-stable-policy-url'] = {
    $fixture = New-FirefoxFixture
    $source = Join-Path $work 'developer output\vitrina.xpi'
    Write-Text $source 'Developer build must become the stable managed source.'
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root, '-PackagePath', $source)
    $policy = Get-Content (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json') -Raw | ConvertFrom-Json
    Assert ($policy.policies.ExtensionSettings.'vitrina@local'.install_url -eq ([uri]$fixture.Package).AbsoluteUri) 'A development build must not pin policy to ephemeral dist output.'
    Assert ((Get-FileHash $fixture.Package).Hash -eq (Get-FileHash $source).Hash) 'Explicit deployment must stage the new payload at the stable Scoop source.'
}
$tests['repair-preserves-active-only-policy-keys'] = {
    $fixture = New-FirefoxFixture
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    Write-Text $durable '{"policies":{"DisableTelemetry":true}}'
    Write-Text $active '{"ownerMetadata":"keep-active","policies":{"BlockAboutConfig":true,"Preferences":{"owner.only":{"Value":42,"Status":"default"}}}}'
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $policy = Get-Content $durable -Raw | ConvertFrom-Json
    Assert ($policy.policies.BlockAboutConfig -and $policy.policies.DisableTelemetry) 'Merge must preserve unrelated active and persisted policy keys.'
    Assert ($policy.ownerMetadata -eq 'keep-active' -and $policy.policies.Preferences.'owner.only'.Value -eq 42) 'Merge must preserve nested active-only keys and metadata.'
}
$tests['repair-preserves-unrelated-fields-inside-managed-policy-rule'] = {
    $fixture = New-FirefoxFixture
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    Write-Text $durable '{"policies":{"ExtensionSettings":{"vitrina@local":{"installation_mode":"blocked","install_url":"https://old.invalid/vitrina.xpi","updates_disabled":false,"owner_note":"keep-persisted"}}}}'
    $source = ([uri]$fixture.Package).AbsoluteUri
    Write-Text $active ('{"policies":{"ExtensionSettings":{"vitrina@local":{"installation_mode":"force_installed","install_url":"' + $source + '","updates_disabled":true,"admin_note":"keep-active"}}}}')
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $rule = (Get-Content $durable -Raw | ConvertFrom-Json).policies.ExtensionSettings.'vitrina@local'
    Assert ($rule.installation_mode -eq 'force_installed' -and $rule.install_url -eq $source -and $rule.updates_disabled) 'Repair must set only the managed policy fields.'
    Assert ($rule.owner_note -eq 'keep-persisted' -and $rule.admin_note -eq 'keep-active') "Repair must preserve unrelated fields in the extension rule: $($rule | ConvertTo-Json -Compress)"
}
$tests['repair-refuses-conflicting-unrelated-policy-values'] = {
    $fixture = New-FirefoxFixture
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    Write-Text $durable '{"policies":{"BlockAboutConfig":false}}'
    Write-Text $active '{"policies":{"BlockAboutConfig":true}}'
    $beforeDurable = (Get-FileHash $durable).Hash
    $beforeActive = (Get-FileHash $active).Hash
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root) -AllowFailure
    Assert ($result.Code -ne 0 -and $result.Text -match 'conflict') 'Repair must refuse conflicting owner policy values.'
    Assert ((Get-FileHash $durable).Hash -eq $beforeDurable -and (Get-FileHash $active).Hash -eq $beforeActive) 'Conflict detection must happen before either policy file changes.'
    Assert (-not (Test-Path (Join-Path $fixture.Profile 'user.js'))) 'Conflict refusal must not change preferences.'
}
$tests['remove-refuses-nonboolean-managed-policy-value'] = {
    $fixture = New-FirefoxFixture
    $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    $foreign = Get-Content $active -Raw | ConvertFrom-Json
    $foreign.policies.ExtensionSettings.'vitrina@local'.updates_disabled = 'true'
    Write-Text $active ($foreign | ConvertTo-Json -Depth 50)
    $beforeDurable = (Get-FileHash $durable).Hash
    $beforeActive = (Get-FileHash $active).Hash
    $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root) -AllowFailure
    Assert ($result.Code -ne 0 -and $result.Text -match 'not owned|changed') 'A string true is not the boolean managed value and must not establish policy ownership.'
    Assert ((Get-FileHash $durable).Hash -eq $beforeDurable -and (Get-FileHash $active).Hash -eq $beforeActive) 'Removal must preserve both policy files when a managed value has a foreign JSON type.'
}
$tests['remove-refuses-malformed-policy-ownership-strings'] = {
    foreach ($policyName in @('persisted', 'active')) {
        foreach ($fieldSet in @('installation_mode', 'install_url', 'installation_mode,install_url')) {
            foreach ($shape in @('empty', 'single', 'mixed')) {
                $field = $fieldSet
                $fixture = New-FirefoxFixture
                $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
                $paths = @{
                    persisted = (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json')
                    active = (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
                }
                $document = Get-Content $paths[$policyName] -Raw | ConvertFrom-Json
                $rule = $document.policies.ExtensionSettings.'vitrina@local'
                foreach ($ownershipField in ($fieldSet -split ',')) {
                    $owned = $rule.$ownershipField
                    switch ($shape) {
                        empty { $rule.$ownershipField = @() }
                        single { $rule.$ownershipField = @($owned) }
                        mixed { $rule.$ownershipField = @('foreign-value', $owned) }
                    }
                }
                Write-Text $paths[$policyName] ($document | ConvertTo-Json -Depth 50)
                $target = Join-Path $fixture.Profile 'extensions\vitrina@local.xpi'
                $metadataPath = Join-Path $fixture.Profile 'extensions.json'
                Write-Text $target 'Preserve the payload when policy ownership is unproven.'
                Write-Text $metadataPath (@{ addons = @(@{
                    id = 'vitrina@local'; path = $target; sourceURI = ([uri]$fixture.Package).AbsoluteUri
                }) } | ConvertTo-Json -Depth 10)
                $before = @{}
                foreach ($path in @($paths['persisted'], $paths['active'], $target, $metadataPath)) {
                    $before[$path] = (Get-FileHash $path).Hash
                }
                $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root) -AllowFailure
                Assert ($result.Code -ne 0 -and $result.Text -match 'not owned|changed') "Removal must refuse a $shape array for $policyName $field, not coerce it to an owned string."
                foreach ($path in $before.Keys) {
                    Assert (Test-Path -LiteralPath $path -PathType Leaf) "Refused removal must retain $path for $policyName $field $shape."
                    Assert ((Get-FileHash $path).Hash -eq $before[$path]) "Refused removal must preserve exact policy, metadata and XPI bytes for $policyName $field $shape."
                }
            }
        }
    }
}
$tests['remove-refuses-malformed-policy-rule-presence'] = {
    foreach ($policyName in @('persisted', 'active')) {
        foreach ($ruleJson in @('[]', 'null', 'false', '0', '""', '{}')) {
            $fixture = New-FirefoxFixture
            $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
            $paths = @{
                persisted = (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json')
                active = (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
            }
            Write-Text $paths[$policyName] ('{"policies":{"ExtensionSettings":{"vitrina@local":' + $ruleJson + '}}}')
            $before = @{}
            foreach ($path in $paths.Values) { $before[$path] = (Get-FileHash $path).Hash }
            $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root) -AllowFailure
            Assert ($result.Code -ne 0 -and $result.Text -match 'not owned|changed') "A present $ruleJson rule in the $policyName policy must not silently evade ownership validation."
            foreach ($path in $before.Keys) {
                Assert ((Get-FileHash $path).Hash -eq $before[$path]) "Malformed $policyName rule $ruleJson must leave both policy files byte-for-byte unchanged."
            }
        }
    }
}
$tests['remove-refuses-policy-rule-owned-by-another-manager'] = {
    $foreignValues = [ordered]@{
        installation_mode = 'blocked'
        install_url = 'file:///C:/owner/vitrina.xpi'
        updates_disabled = $false
    }
    foreach ($policyName in @('persisted', 'active')) {
        foreach ($field in $foreignValues.Keys) {
            $fixture = New-FirefoxFixture
            $paths = @{
                persisted = (Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json')
                active = (Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json')
            }
            $null = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
            $foreign = Get-Content $paths[$policyName] -Raw | ConvertFrom-Json
            $foreign.policies.ExtensionSettings.'vitrina@local'.$field = $foreignValues[$field]
            $foreign.policies.ExtensionSettings.'vitrina@local' | Add-Member -NotePropertyName owner_note -NotePropertyValue 'keep-foreign'
            Write-Text $paths[$policyName] (($foreign | ConvertTo-Json -Depth 30) + "`n")
            $beforeDurable = (Get-FileHash $paths['persisted']).Hash
            $beforeActive = (Get-FileHash $paths['active']).Hash
            $result = Invoke-PowerShell $launcher @('remove', '-ScoopRoot', $fixture.Root) -AllowFailure
            Assert ($result.Code -ne 0 -and $result.Text -match 'not owned|changed') "Removal must refuse a foreign $field value in the $policyName policy even when the other file is owned."
            Assert ((Get-FileHash $paths['persisted']).Hash -eq $beforeDurable -and (Get-FileHash $paths['active']).Hash -eq $beforeActive) "Refused removal must preserve both policy files byte-for-byte for foreign $policyName $field."
        }
    }
}
$tests['repair-rolls-back-earlier-policy-write-if-later-write-fails'] = {
    $fixture = New-FirefoxFixture
    $durable = Join-Path $fixture.Root 'persist\firefox-developer\distribution\policies.json'
    $active = Join-Path $fixture.Root 'apps\firefox-developer\current\distribution\policies.json'
    Write-Text $durable '{"policies":{"DisableTelemetry":true}}'
    Write-Text $active '{"policies":{"BlockAboutConfig":true}}'
    $originalUserJs = 'user_pref("owner.preference", 9);'
    Write-Text (Join-Path $fixture.Profile 'user.js') $originalUserJs
    $beforeDurable = (Get-FileHash $durable).Hash
    $beforeActive = (Get-FileHash $active).Hash
    $beforePackage = (Get-FileHash $fixture.Package).Hash
    $stream = [IO.File]::Open($active, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root) -AllowFailure
        Assert ($result.Code -ne 0) 'A read-locked active policy must reject repair.'
    } finally { $stream.Dispose() }
    Assert ((Get-FileHash $durable).Hash -eq $beforeDurable) 'Failure must roll back the earlier persistent policy write.'
    Assert ((Get-FileHash $active).Hash -eq $beforeActive) 'Failure must preserve the locked active policy.'
    Assert ((Get-FileHash $fixture.Package).Hash -eq $beforePackage) 'Failure must roll back staged package bytes.'
    Assert ((Get-Content (Join-Path $fixture.Profile 'user.js') -Raw) -ceq $originalUserJs) 'Failure must leave user preferences unchanged.'
}
$tests['repair-handles-spaced-multiline-preferences'] = {
    $fixture = New-FirefoxFixture
    $userJs = Join-Path $fixture.Profile 'user.js'
    Write-Text $userJs @'
// user_pref("xpinstall.signatures.required", true); Keep this comment.
user_pref (
    "xpinstall.signatures.required", true
); user_pref("owner.preference", 9);
user_pref("extensions.experiments.enabled", false); // Keep trailing owner comment.
'@
    $result = Invoke-PowerShell $launcher @('repair', '-ScoopRoot', $fixture.Root)
    $text = Get-Content $userJs -Raw
    Assert ($text -notmatch '(?s)user_pref\s+\(\s*"xpinstall.signatures.required", true') 'Repair must replace spaced multiline managed assignments.'
    Assert ($text.Contains('user_pref("owner.preference", 9);') -and $text.Contains('// Keep trailing owner comment.')) 'Repair must preserve other assignments and inline comments.'
    Assert ($text.Contains('// user_pref("xpinstall.signatures.required", true); Keep this comment.')) 'Commented examples must survive unchanged.'
}
$tests['build-excludes-editor-transient-files'] = {
    $copy = Join-Path $work 'isolated build source'
    New-Item -ItemType Directory -Path $copy -Force | Out-Null
    Copy-Item (Join-Path $repo 'build.ps1') $copy
    Write-Text (Join-Path $copy 'extension\manifest.json') '{"name":"Build fixture","version":"0.0.1"}'
    Write-Text (Join-Path $copy 'extension\.hermes-tmp.fixture') 'Transient editor sidecar must never ship.'
    $output = Join-Path $copy 'dist'
    $result = Invoke-PowerShell (Join-Path $copy 'build.ps1') @('-OutputDirectory', $output)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead((Join-Path $output 'vitrina.xpi'))
    try {
        Assert (-not @($zip.Entries | Where-Object { $_.FullName -like '*.hermes-tmp*' }).Count) 'Build must exclude transient editor files from the XPI.'
    } finally { $zip.Dispose() }
}
$tests['build-output-directory'] = {
    $output = Join-Path $work 'selected output'
    Write-Text (Join-Path $output 'keep.txt') 'Keep unrelated files.'
    $result = Invoke-PowerShell (Join-Path $repo 'build.ps1') @('-OutputDirectory', $output)
    Assert (Test-Path (Join-Path $output 'vitrina.xpi')) 'The selected output must contain vitrina.xpi.'
    Assert ((Get-Content (Join-Path $output 'keep.txt') -Raw) -eq 'Keep unrelated files.') 'Build must not delete unrelated output files.'
}
$failed = 0
$executed = 0
try {
    foreach ($name in $tests.Keys) {
        if ($name -notlike $Case) { continue }
        $executed++
        try { & $tests[$name]; Write-Host "PASS $name" }
        catch { $failed++; Write-Host "FAIL ${name}: $_" }
    }
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
Write-Host "$($executed - $failed)/$executed packaging tests passed."
if (-not $executed) { throw "No test matches: $Case" }
if ($failed) { exit 1 }
