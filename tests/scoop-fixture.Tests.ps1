#Requires -Version 5.1
# Exercise real Scoop lifecycle commands against disposable loopback-only fixtures.
[CmdletBinding()]
param(
    [string]$ScoopCore = (Join-Path $env:USERPROFILE 'scoop\apps\scoop\current'),
    [string]$PreviousXpi,
    [switch]$KeepFixture
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scoop-fixture.helpers.ps1')
$repo = Split-Path $PSScriptRoot -Parent
$fixture = Join-Path (Join-Path $env:LOCALAPPDATA 'hermes\cache\scratch') ('vitrina-scoop-' + [guid]::NewGuid().ToString('N'))
$resultPath = $fixture + '.result.json'
$previousUrl = 'https://github.com/hrkcz001/vitrina/releases/download/v1.1.11-vitrina/vitrina.xpi'
$previousHash = '6c1608d13c6fcf2778558c4e1505086548bb723cad36d0371f1672abaa0c97ed'
$checks = @()
$upgradeCases = @()
$completed = $false
$lifecycleError = $null
$version = $null
$newZip = $null
$currentHash = $null
$currentXpiHash = $null
$root = Join-Path $fixture 'custom scoop'
$publisher = Join-Path $fixture 'publisher'
$utf8 = New-Object Text.UTF8Encoding($false)
$server = $null
$saved = @{}
$userPathBefore = [Environment]::GetEnvironmentVariable('PATH', 'User')
foreach ($name in @('SCOOP', 'SCOOP_GLOBAL', 'SCOOP_CACHE', 'XDG_CONFIG_HOME', 'PATH')) { $saved[$name] = [Environment]::GetEnvironmentVariable($name) }
function Write-Text($Path, $Text) {
    New-Item -ItemType Directory -Path (Split-Path $Path -Parent) -Force | Out-Null
    [IO.File]::WriteAllText($Path, $Text, $utf8)
}
function Write-Json($Path, $Value) { Write-Text $Path (($Value | ConvertTo-Json -Depth 50) + "`n") }
function Assert($Condition, $Message) { if (-not $Condition) { throw $Message } }
function Pass($Message) { $script:checks += $Message; Write-Host "PASS $Message" }
function Get-ProfileSnapshot {
    # parent.lock is held exclusively in the locked case; the fixture alone
    # creates/opens that empty coordination file, so compare every other entry.
    $entries = foreach ($item in Get-ChildItem -LiteralPath $profile -Recurse -Force | Sort-Object FullName) {
        $relative = $item.FullName.Substring($profile.Length + 1)
        if ($relative -eq 'parent.lock') { continue }
        if ($item.PSIsContainer) { "directory $relative" }
        else { "file $relative $((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash)" }
    }
    return ($entries -join "`n")
}
function Publish-Manifest($Archive) {
    & (Join-Path $repo 'packaging\Build-Manifest.ps1') -Archive $Archive -OutputPath $manifestPath
    $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
    $manifest.url = "$base/$([IO.Path]::GetFileName($Archive))"
    $manifest.PSObject.Properties.Remove('checkver')
    $manifest.PSObject.Properties.Remove('autoupdate')
    Write-Json $manifestPath $manifest
}
function Run-Scoop([string[]]$Arguments, [switch]$Failure) {
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $lines = & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $root 'apps\scoop\current\bin\scoop.ps1') @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    $text = ($lines | ForEach-Object { $_.ToString() }) -join "`n"
    [IO.File]::AppendAllText((Join-Path $fixture 'scoop.log'), "`n> scoop $($Arguments -join ' ')`n$text`n", $utf8)
    Write-Host $text
    # Some Scoop download failures print ERROR but return zero; guard both paths.
    Assert-ScoopResult -ExitCode $code -Text $text -Failure:$Failure
}
try {
    New-Item -ItemType Directory -Path $publisher -Force | Out-Null
    $core = Join-Path $root 'apps\scoop\current'
    New-Item -ItemType Directory -Path $core -Force | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $ScoopCore -Force | Where-Object { $_.Name -ne '.git' }) { Copy-Item -LiteralPath $item.FullName -Destination $core -Recurse -Force }
    # Redirect only the copy's Start Menu endpoint; never create owner shortcuts.
    $shortcutFile = Join-Path $core 'lib\shortcuts.ps1'
    $shortcutCode = [IO.File]::ReadAllText($shortcutFile)
    $shortcutCall = "[System.IO.Path]::Combine([Environment]::GetFolderPath(`$startmenu), 'Programs', 'Scoop Apps')"
    Assert ($shortcutCode.Contains($shortcutCall)) 'Cannot locate Scoop shortcut endpoint; refuse a non-isolated test.'
    $shortcutCode = $shortcutCode.Replace($shortcutCall, "[System.IO.Path]::Combine(`$env:SCOOP, 'shortcuts')")
    [IO.File]::WriteAllText($shortcutFile, $shortcutCode, $utf8)
    # Scoop persists shim PATH through HKCU even with a custom SCOOP root.
    # Keep its real install/update/uninstall machinery, but sandbox this endpoint.
    $coreFile = Join-Path $core 'lib\core.ps1'
    $coreCode = [IO.File]::ReadAllText($coreFile)
    $pathCall = 'Add-Path -Path $abs_shimdir -Global:$global'
    Assert ($coreCode.Contains($pathCall)) 'Cannot locate Scoop shim PATH endpoint; refuse a non-isolated test.'
    $coreCode = $coreCode.Replace($pathCall, '# Fixture shims are process-local; never change HKCU PATH.')
    [IO.File]::WriteAllText($coreFile, $coreCode, $utf8)
    $env:SCOOP = $root
    $env:SCOOP_GLOBAL = Join-Path $fixture 'global'
    $env:SCOOP_CACHE = Join-Path $fixture 'cache'
    $env:XDG_CONFIG_HOME = Join-Path $fixture 'config'
    New-Item -ItemType Directory -Path (Join-Path $root 'shims') -Force | Out-Null
    $env:PATH = (Join-Path $root 'shims') + ';' + $saved.PATH
    Write-Json (Join-Path $env:XDG_CONFIG_HOME 'scoop\config.json') @{
        last_update = [datetime]::Now.ToString('o')
        'aria2-enabled' = $false
        use_external_7zip = $false
        use_sqlite_cache = $false
    }
    $listener = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Loopback, 0)
    $listener.Start(); $port = $listener.LocalEndpoint.Port; $listener.Stop()
    $python = (Get-Command python3.exe).Source
    $server = Start-Process -FilePath $python -ArgumentList ('-m http.server ' + $port + ' --bind 127.0.0.1 --directory "' + $publisher + '"') -PassThru -RedirectStandardOutput (Join-Path $fixture 'publisher.log') -RedirectStandardError (Join-Path $fixture 'publisher-errors.log') -WindowStyle Hidden
    $base = "http://127.0.0.1:$port"
    Write-Text (Join-Path $publisher 'health.txt') 'fixture'
    $online = $false
    foreach ($attempt in 1..30) {
        try { $response = Invoke-WebRequest "$base/health.txt" -UseBasicParsing; $online = ($response.StatusCode -eq 200); break }
        catch { Start-Sleep -Milliseconds 100 }
    }
    Assert $online 'The loopback fixture publisher did not start.'
    $old = Join-Path $fixture 'old'
    New-Item -ItemType Directory -Path $old -Force | Out-Null
    foreach ($file in @('vitrina.ps1', 'vitrina.cmd', 'vitrina.vbs')) { Copy-Item (Join-Path $repo "packaging\$file") $old }
    Copy-Item (Join-Path $repo 'LICENSE') $old
    # No previous Scoop package was published. This is a NEW test-only envelope
    # using today's wrappers around the byte-identical, published 1.1.11 XPI.
    Write-Text (Join-Path $old 'TEST-ONLY-ENVELOPE.txt') "Newly constructed test-only Scoop envelope; not a historical Scoop release.`nXPI source: $previousUrl`nPinned XPI SHA256: $previousHash`nWrappers: current checkout. Firefox dependency: explicit non-executable stub."
    $oldXpi = Join-Path $old 'vitrina.xpi'
    if ($PreviousXpi) { Copy-Item -LiteralPath $PreviousXpi -Destination $oldXpi }
    else {
        $tls = [Net.ServicePointManager]::SecurityProtocol
        try {
            [Net.ServicePointManager]::SecurityProtocol = $tls -bor [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest $previousUrl -OutFile $oldXpi -UseBasicParsing
        } finally { [Net.ServicePointManager]::SecurityProtocol = $tls }
    }
    Assert ((Get-FileHash -LiteralPath $oldXpi -Algorithm SHA256).Hash -eq $previousHash) 'Previous XPI must match the pinned published 1.1.11 SHA256.'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $previousArchive = [IO.Compression.ZipFile]::OpenRead($oldXpi)
    try {
        $reader = New-Object IO.StreamReader($previousArchive.GetEntry('manifest.json').Open())
        try { $previousManifest = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    } finally { $previousArchive.Dispose() }
    Assert ($previousManifest.version -eq '1.1.11' -and $previousManifest.browser_specific_settings.gecko.id -eq 'vitrina@local') 'Published previous XPI identity/version mismatch.'
    Pass 'published previous 1.1.11 XPI hash and manifest verified in a newly constructed test-only envelope'
    $oldZip = Join-Path $publisher 'vitrina-1.1.11-windows.zip'
    Compress-Archive (Join-Path $old '*') $oldZip
    $bucket = Join-Path $root 'buckets\hrkcz001\bucket'
    $manifestPath = Join-Path $bucket 'vitrina.json'
    Publish-Manifest $oldZip
    $dependency = Join-Path $fixture 'dependency'
    Write-Text (Join-Path $dependency 'firefox.exe') 'Explicit stub dependency. Never run as a browser.'
    Write-Text (Join-Path $dependency 'profile\bookmarks.fixture') 'Original persisted bookmarks.'
    Write-Text (Join-Path $dependency 'distribution\policies.json') '{"policies":{"DisableTelemetry":true}}'
    $dependencyZip = Join-Path $publisher 'firefox-fixture.zip'
    Compress-Archive (Join-Path $dependency '*') $dependencyZip
    Write-Json (Join-Path $root 'buckets\versions\bucket\firefox-developer.json') @{
        version = '0.0.1'; description = 'Disposable Firefox dependency fixture'; homepage = 'https://www.mozilla.org'; license = 'MPL-2.0'
        url = "$base/firefox-fixture.zip"; hash = (Get-FileHash $dependencyZip).Hash.ToLowerInvariant(); persist = @('distribution', 'profile')
    }
    Run-Scoop @('install', 'hrkcz001/vitrina', '--no-update-scoop')
    $profile = Join-Path $root 'persist\firefox-developer\profile'
    $target = Join-Path $profile 'extensions\vitrina@local.xpi'
    Assert (-not (Test-Path $target)) 'Plain install must not deploy into the existing Firefox profile.'
    Assert (-not (Test-Path (Join-Path $profile 'user.js'))) 'Plain install must not change Firefox security preferences.'
    $policyFile = Join-Path $root 'persist\firefox-developer\distribution\policies.json'
    Assert ((Get-Content $policyFile -Raw) -ceq '{"policies":{"DisableTelemetry":true}}') 'Plain install must not change dependency policies.'
    Pass 'actual plain install leaves profile and security policies unchanged'
    & (Join-Path $root 'shims\vitrina.cmd') repair | Out-Null
    Assert ($LASTEXITCODE -eq 0) 'Explicit initial deployment must succeed.'
    $status = (& (Join-Path $root 'shims\vitrina.cmd') status) | ConvertFrom-Json
    Assert ($LASTEXITCODE -eq 0 -and $status.DeploymentMode -eq 'policy-only' -and -not $status.ProfileXpiPresent -and -not $status.RuntimeVerified) 'Explicit repair must report policy-only state without claiming runtime activation.'
    Assert ($status.StableSourceUri -eq ([uri](Join-Path $root 'apps\vitrina\current\vitrina.xpi')).AbsoluteUri) 'Explicit repair must use the stable current package source.'
    Assert ((Get-FileHash (Join-Path $root 'apps\vitrina\current\vitrina.xpi')).Hash -eq $previousHash) 'Explicit repair must point at the real previous published XPI.'
    Write-Text (Join-Path $profile 'owner-edited.fixture') 'Owner changes must survive every lifecycle operation.'
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $root 'shortcuts\Vitrina.lnk'))
    Assert ($shortcut.TargetPath -eq (Join-Path $root 'apps\vitrina\current\vitrina.vbs')) 'GUI shortcut must target stable current.'
    Pass 'actual clean install, real previous published XPI as the stable package source, dependency persistence, stable GUI shortcut'
    # Upgrade from the explicit old payload to a build of the current checkout.
    & (Join-Path $repo 'packaging\Build-Package.ps1') -OutputDirectory $publisher
    $version = (Get-Content (Join-Path $repo 'extension\manifest.json') -Raw | ConvertFrom-Json).version
    $newZip = Join-Path $publisher "vitrina-$version-windows.zip"
    Assert ([version]$version -gt [version]'1.1.11') 'The checkout must be newer than the pinned previous release.'
    $currentHash = (Get-FileHash -LiteralPath $newZip -Algorithm SHA256).Hash.ToLowerInvariant()
    $currentArchiveExtract = Join-Path $fixture 'current-archive'
    Expand-Archive -LiteralPath $newZip -DestinationPath $currentArchiveExtract -Force
    $currentXpiExpectedHash = (Get-FileHash -LiteralPath (Join-Path $currentArchiveExtract 'vitrina.xpi') -Algorithm SHA256).Hash
    Publish-Manifest $newZip
    $activePolicy = Join-Path $root 'apps\firefox-developer\current\distribution\policies.json'
    # Two genuine old-to-new Scoop updates, not an update followed by a lock.
    foreach ($lockedUpdate in @($true, $false)) {
        $case = if ($lockedUpdate) { 'locked' } else { 'unlocked' }
        $oldHash = (Get-FileHash (Join-Path $root 'apps\vitrina\current\vitrina.xpi')).Hash
        Assert ($oldHash -eq $previousHash) "$case update must start from the published previous XPI."
        $oldPolicy = [IO.File]::ReadAllText($policyFile)
        $oldPreferences = [IO.File]::ReadAllText((Join-Path $profile 'user.js'))
        $oldActivePolicy = [IO.File]::ReadAllText($activePolicy)
        $lock = $null
        try {
            if ($lockedUpdate) {
                $lock = [IO.File]::Open((Join-Path $profile 'parent.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
            }
            $beforeStatus = (& (Join-Path $root 'shims\vitrina.cmd') status) | ConvertFrom-Json
            Assert ($LASTEXITCODE -eq 0 -and $beforeStatus.ProfileLocked -eq $lockedUpdate) "$case update has the wrong pre-update lock state."
            $profileBeforeUpdate = Get-ProfileSnapshot
            Run-Scoop @('update', 'vitrina')
            Assert ((Get-ProfileSnapshot) -ceq $profileBeforeUpdate) "$case Scoop upgrade changed the profile inventory or file contents."
            Assert ((Get-FileHash (Join-Path $root 'apps\vitrina\current\vitrina.xpi')).Hash -eq $currentXpiExpectedHash) "$case Scoop upgrade must install the current checkout package bytes."
            Assert ([IO.File]::ReadAllText($policyFile) -ceq $oldPolicy) "$case Scoop upgrade must not change persistent policy."
            Assert ([IO.File]::ReadAllText($activePolicy) -ceq $oldActivePolicy) "$case Scoop upgrade must not change active policy."
            Assert ([IO.File]::ReadAllText((Join-Path $profile 'user.js')) -ceq $oldPreferences) "$case Scoop upgrade must not change security preferences."
            $installedXpi = Join-Path $root 'apps\vitrina\current\vitrina.xpi'
            $currentXpiHash = (Get-FileHash $installedXpi).Hash.ToLowerInvariant()
            Assert ($currentXpiHash -ne $previousHash) 'Update must install the distinct current checkout payload.'
            $installedManifest = Get-Content (Join-Path $root 'apps\vitrina\current\scoop-manifest.json') -Raw | ConvertFrom-Json
            Assert ($installedManifest.version -eq $version -and $installedManifest.hash -eq $currentHash) 'Scoop did not install the current checkout package.'
            $installInfo = Get-Content (Join-Path $root 'apps\vitrina\current\scoop-install.json') -Raw | ConvertFrom-Json
            Assert (-not $installInfo.hold) 'Vitrina must remain eligible for ordinary Scoop updates.'
            $status = (& (Join-Path $root 'shims\vitrina.cmd') status) | ConvertFrom-Json
            $expectedNeedsRepair = $false
            $expectedPendingRepair = $false
            Assert ($LASTEXITCODE -eq 0 -and $status.ProfileLocked -eq $lockedUpdate -and $status.NeedsRepair -eq $expectedNeedsRepair -and $status.PendingRepair -eq $expectedPendingRepair) "$case update must report truthful policy-only and lock state. Actual: $($status | ConvertTo-Json -Compress) LockPathExists: $(Test-Path (Join-Path $profile 'parent.lock'))"
            if ($lockedUpdate) {
                Run-Scoop @('uninstall', 'vitrina') -Failure
                Assert (Test-Path $installedXpi) 'A locked-profile uninstall must abort without deleting the application.'
                Assert ((Get-FileHash (Join-Path $root 'apps\vitrina\current\vitrina.xpi')).Hash -eq $currentXpiHash) 'A rejected locked uninstall changed the application payload.'
                Assert ((Get-ProfileSnapshot) -ceq $profileBeforeUpdate) 'A rejected locked uninstall changed the profile inventory or file contents.'
            }
            $upgradeCases += [pscustomobject]@{
                Case = $case; FromVersion = '1.1.11'; ToVersion = $installedManifest.version
                ProfileLockedBeforeUpdate = $beforeStatus.ProfileLocked
                ProfileLockedAfterUpdate = $status.ProfileLocked
                NeedsRepair = $status.NeedsRepair; PendingRepair = $status.PendingRepair
                ProfileUnchanged = $true; PersistentPolicyUnchanged = $true; ActivePolicyUnchanged = $true
                DeployedXpiSHA256 = $null
                PackageXpiSHA256 = $currentXpiHash
            }
            Pass "actual $case previous-release-to-checkout update leaves profile, preferences and policies unchanged; truthful repair state; no Scoop hold"
        } finally { if ($lock) { $lock.Dispose() } }
        & (Join-Path $root 'shims\vitrina.cmd') repair | Out-Null
        Assert ($LASTEXITCODE -eq 0) "Explicit repair after $case update and profile unlock must succeed."
        Assert ($LASTEXITCODE -eq 0 -and -not (& (Join-Path $root 'shims\vitrina.cmd') status | ConvertFrom-Json).ProfileXpiPresent) 'Repair after update must keep policy-only profile deployment.'
        Assert ((Get-Content (Join-Path $profile 'owner-edited.fixture') -Raw) -ceq 'Owner changes must survive every lifecycle operation.') 'Upgrade lost profile edits.'
        Pass "explicit repair after $case update reports policy-only deployment and retains owner edits"
        if ($lockedUpdate) {
            # Reset through real uninstall/install commands for the separate
            # unlocked case. Never relabel a no-op update as another upgrade.
            Run-Scoop @('uninstall', 'vitrina')
            Publish-Manifest $oldZip
            Run-Scoop @('install', 'hrkcz001/vitrina', '--no-update-scoop')
            & (Join-Path $root 'shims\vitrina.cmd') repair | Out-Null
            Assert ($LASTEXITCODE -eq 0 -and (Get-FileHash (Join-Path $root 'apps\vitrina\current\vitrina.xpi')).Hash -eq $previousHash) 'Could not reset the separate unlocked case to the previous published XPI.'
            Publish-Manifest $newZip
        }
    }
    Run-Scoop @('uninstall', 'vitrina')
    Assert (Test-Path (Join-Path $profile 'owner-edited.fixture')) 'Uninstall deleted the dependency profile.'
    Assert (-not (Test-Path $target)) 'Uninstall left the managed XPI behind.'
    $policies = Get-Content (Join-Path $root 'persist\firefox-developer\distribution\policies.json') -Raw | ConvertFrom-Json
    Assert (-not $policies.policies.ExtensionSettings.'vitrina@local') 'Uninstall left a force-install policy behind.'
    Assert ($policies.policies.DisableAppUpdate -and $policies.policies.DisableTelemetry) 'Uninstall deleted unrelated Firefox policies.'
    Assert (-not (Test-Path (Join-Path $root 'shortcuts\Vitrina.lnk'))) 'Uninstall left the GUI shortcut behind.'
    Pass 'actual uninstall, managed policy detached, Firefox data retained'
    Stop-Process -Id $server.Id -Force; $server.WaitForExit(); $server = $null
    Run-Scoop @('list')
    Pass 'actual offline listing'
    Run-Scoop @('install', 'hrkcz001/vitrina', '--no-update-scoop')
    Assert (Test-Path (Join-Path $profile 'owner-edited.fixture')) 'Offline cached reinstall lost profile data.'
    Assert (-not (Test-Path $target)) 'Offline cached reinstall must still require explicit deployment.'
    $policiesBeforeRepair = [IO.File]::ReadAllText($policyFile)
    Assert ($policiesBeforeRepair -notmatch 'force_installed') 'Offline cached reinstall must not silently force-install an extension.'
    & (Join-Path $root 'shims\vitrina.cmd') repair | Out-Null
    Assert ($LASTEXITCODE -eq 0 -and -not (& (Join-Path $root 'shims\vitrina.cmd') status | ConvertFrom-Json).ProfileXpiPresent) 'Explicit deployment must work offline from the cached package without profile XPI pre-copy.'
    Pass 'actual offline cached reinstall'
    Run-Scoop @('uninstall', 'vitrina', '--purge')
    Assert (Test-Path (Join-Path $profile 'owner-edited.fixture')) 'Purging Vitrina must never purge Firefox-owned data.'
    Pass 'Vitrina purge preserves dependency-owned profile'
    $offline = Get-Content $manifestPath -Raw | ConvertFrom-Json
    $offline.url = "$base/uncached-offline-fixture.zip"
    Write-Json (Join-Path $bucket 'vitrina-offline-fixture.json') $offline
    Run-Scoop @('install', 'hrkcz001/vitrina-offline-fixture', '--no-update-scoop') -Failure
    Assert (-not (Test-Path (Join-Path $root "apps\vitrina-offline-fixture\$version\vitrina.xpi"))) 'Uncached publisher failure must not create a usable installed payload.'
    Assert (Test-Path (Join-Path $profile 'owner-edited.fixture')) 'An unavailable uncached publisher must not touch existing Firefox data.'
    Pass 'unavailable uncached publisher fails without profile mutation'
    Assert ([Environment]::GetEnvironmentVariable('PATH', 'User') -ceq $userPathBefore) 'Fixture must not change user PATH.'
    Pass 'user PATH unchanged'
    $completed = $true
} catch {
    $lifecycleError = $_
    throw
} finally {
    if ($server) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue; $server.WaitForExit() }
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    $result = [ordered]@{
        Passed = $completed; Fixture = $fixture; Version = $version
        PreviousXpiURL = $previousUrl; PreviousXpiSHA256 = $previousHash
        PreviousEnvelope = 'Newly constructed test-only Scoop envelope using current wrappers; not a previously published Scoop package.'
        FirefoxDependency = 'Explicit non-executable stub; no native browser or UI proof.'
        ArchiveSHA256 = $currentHash; CurrentXpiSHA256 = $currentXpiHash
        Checks = $checks; CheckCount = $checks.Count; UpgradeCases = $upgradeCases
        Error = $(if ($lifecycleError) { $lifecycleError.ToString() } else { $null })
        Cleanup = $(if ($KeepFixture) { 'Kept by request' } else { 'Pending' })
    }
    # Evidence survives cleanup, including the original error on a failed run.
    Write-Json $resultPath $result
    if (Test-Path (Join-Path $fixture 'scoop.log')) { Copy-Item (Join-Path $fixture 'scoop.log') ($fixture + '.scoop.log') }
    if (-not $KeepFixture) {
        try {
            Remove-ScoopFixture $fixture
            $result.Cleanup = 'Removed without traversing junction targets'
        } catch {
            $result.Passed = $false
            $result.Cleanup = $_.ToString()
            if ($lifecycleError) { Write-Warning "Fixture cleanup also failed: $_" }
            else { Write-Json $resultPath $result; throw }
        }
    }
    Write-Json $resultPath $result
    Write-Host "Fixture evidence: $resultPath"
}
