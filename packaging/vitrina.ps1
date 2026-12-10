#Requires -Version 5.1
# Portable Scoop entry point. Never selects a profile under AppData.
[CmdletBinding()]
param(
    [Parameter(Position = 0)][ValidateSet('status', 'repair', 'launch', 'remove')][string]$Action = 'launch',
    [string]$ScoopRoot,
    [string]$PackagePath
)
$ErrorActionPreference = 'Stop'

function Read-Text($Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) { return [IO.File]::ReadAllText($Path) }
    return ''
}

function Merge-MissingProperties($Destination, $Source, $Prefix = '') {
    foreach ($property in $Source.PSObject.Properties) {
        $name = if ($Prefix) { $Prefix + '.' + $property.Name } else { $property.Name }
        $current = $Destination.PSObject.Properties[$property.Name]
        if (-not $current) { $Destination | Add-Member -NotePropertyName $property.Name -NotePropertyValue $property.Value }
        elseif ($name -in @('policies.DisableAppUpdate', 'policies.Preferences.xpinstall.signatures.required', 'policies.Preferences.extensions.experiments.enabled', 'policies.ExtensionSettings.vitrina@local.installation_mode', 'policies.ExtensionSettings.vitrina@local.install_url', 'policies.ExtensionSettings.vitrina@local.updates_disabled')) {
            # Explicit repair replaces only these managed values.
            continue
        } elseif ($current.Value -is [pscustomobject] -and $property.Value -is [pscustomobject]) {
            Merge-MissingProperties $current.Value $property.Value $name
        } elseif (($current.Value | ConvertTo-Json -Depth 50 -Compress) -cne ($property.Value | ConvertTo-Json -Depth 50 -Compress)) {
            throw "Policy conflict at $name. Resolve the active and persisted policy values before repair."
        }
    }
}

function Write-AtomicBytes($Path, [byte[]]$Bytes) {
    $parent = Split-Path $Path -Parent
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $temporary = Join-Path $parent ('vitrina-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllBytes($temporary, $Bytes)
        if (Test-Path -LiteralPath $Path -PathType Leaf) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $Path) }
    } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force } }
}

function Write-DeploymentTransaction($Writes) {
    $snapshots = @{}
    foreach ($path in $Writes.Keys) {
        $snapshots[$path] = if (Test-Path -LiteralPath $path -PathType Leaf) { [IO.File]::ReadAllBytes($path) } else { $null }
    }
    $completed = New-Object 'System.Collections.Generic.List[string]'
    try {
        foreach ($path in $Writes.Keys) {
            if ($null -eq $Writes[$path]) { [IO.File]::Delete($path) }
            else { Write-AtomicBytes $path $Writes[$path] }
            $completed.Add($path)
        }
    } catch {
        $failure = $_
        $rollbackErrors = @()
        for ($index = $completed.Count - 1; $index -ge 0; $index--) {
            $path = $completed[$index]
            try {
                if ($null -eq $snapshots[$path]) { [IO.File]::Delete($path) }
                else { Write-AtomicBytes $path $snapshots[$path] }
            } catch { $rollbackErrors += "$path : $($_.Exception.Message)" }
        }
        if ($rollbackErrors.Count) { throw "Deployment failed: $failure. Rollback incomplete: $($rollbackErrors -join '; ')" }
        throw $failure
    }
}

function Set-VitrinaExtensionPolicy($Policies, $InstallUri) {
    if (-not $Policies.ExtensionSettings) { $Policies | Add-Member -NotePropertyName ExtensionSettings -NotePropertyValue ([pscustomobject]@{}) -Force }
    $rule = $Policies.ExtensionSettings.PSObject.Properties['vitrina@local']
    if (-not $rule -or $rule.Value -isnot [pscustomobject]) {
        $Policies.ExtensionSettings | Add-Member -NotePropertyName 'vitrina@local' -NotePropertyValue ([pscustomobject]@{}) -Force
        $rule = $Policies.ExtensionSettings.PSObject.Properties['vitrina@local']
    }
    $rule.Value | Add-Member -NotePropertyName installation_mode -NotePropertyValue 'force_installed' -Force
    $rule.Value | Add-Member -NotePropertyName install_url -NotePropertyValue $InstallUri -Force
    $rule.Value | Add-Member -NotePropertyName updates_disabled -NotePropertyValue $true -Force
}

function Test-VitrinaPolicy($Path, $InstallUri) {
    try {
        $policies = (Read-Text $Path | ConvertFrom-Json).policies
        if ($policies.DisableAppUpdate -ne $true) { return $false }
        foreach ($key in $preferences.Keys) {
            $preference = $policies.Preferences.$key
            if ($preference.Value -ne ($preferences[$key] -eq 'true') -or $preference.Status -ne 'locked') { return $false }
        }
        $rule = $policies.ExtensionSettings.'vitrina@local'
        return ($rule.installation_mode -eq 'force_installed' -and $rule.install_url -eq $InstallUri -and $rule.updates_disabled -eq $true)
    } catch { return $false }
}

if (-not $ScoopRoot) {
    # Prefer this installation over a potentially different SCOOP environment.
    $apps = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
    if ((Split-Path $apps -Leaf) -eq 'apps') { $ScoopRoot = Split-Path $apps -Parent }
    elseif ($env:SCOOP) { $ScoopRoot = $env:SCOOP }
    else { $ScoopRoot = Join-Path $env:USERPROFILE 'scoop' }
}
if (-not [IO.Path]::IsPathRooted($ScoopRoot)) { throw 'ScoopRoot must be an absolute path.' }
$ScoopRoot = [IO.Path]::GetFullPath($ScoopRoot).TrimEnd('\', '/')
$browser = Join-Path $ScoopRoot 'apps\firefox-developer\current\firefox.exe'
$profile = Join-Path $ScoopRoot 'persist\firefox-developer\profile'
$stablePackage = Join-Path $ScoopRoot 'apps\vitrina\current\vitrina.xpi'
if (-not $PackagePath) { $PackagePath = $stablePackage }
$PackagePath = [IO.Path]::GetFullPath($PackagePath)
$installUri = ([uri]$stablePackage).AbsoluteUri
$target = Join-Path $profile 'extensions\vitrina@local.xpi'
$userJs = Join-Path $profile 'user.js'
$policyPath = Join-Path $ScoopRoot 'persist\firefox-developer\distribution\policies.json'
$activePolicy = Join-Path (Split-Path $browser -Parent) 'distribution\policies.json'
$lockPath = Join-Path $profile 'parent.lock'
$preferences = [ordered]@{ 'xpinstall.signatures.required' = 'false'; 'extensions.experiments.enabled' = 'true' }
$packageHash = if (Test-Path -LiteralPath $PackagePath) { (Get-FileHash -LiteralPath $PackagePath -Algorithm SHA256).Hash } else { $null }
$installedHash = if (Test-Path -LiteralPath $target) { (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash } else { $null }
$browserRoot = (Join-Path $ScoopRoot 'apps\firefox-developer') + '\'
$running = @(Get-Process -Name firefox -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -and $_.Path.StartsWith($browserRoot, [StringComparison]::OrdinalIgnoreCase)
})
$profileLocked = $false
if (Test-Path -LiteralPath $lockPath) {
    try {
        $probe = [IO.File]::Open($lockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $probe.Dispose()
    } catch { $profileLocked = $true }
}

# Build the preference replacement without writing anything during status.
$existing = Read-Text $userJs
$text = $existing
foreach ($key in $preferences.Keys) {
    $pattern = '(?m)^[ \t]*user_pref\s*\(\s*["'']' + [regex]::Escape($key) + '["'']\s*,\s*[^;]*?\)\s*;[ \t]*(?:\r?\n)?'
    $text = [regex]::Replace($text, $pattern, '')
    if ($text -and -not $text.EndsWith("`n")) { $text += "`r`n" }
    $text += 'user_pref("' + $key + '", ' + $preferences[$key] + ");`r`n"
}
$preferencesReady = ($text -ceq $existing)
$policyReady = (Test-VitrinaPolicy $policyPath $installUri) -and (Test-VitrinaPolicy $activePolicy $installUri)

# A package can be installed without explicit profile deployment. Do not claim
# ownership of a manual installation merely because it uses the same add-on ID.
if ($Action -eq 'remove') {
    $ownedDeployment = $false
    foreach ($path in @($policyPath, $activePolicy)) {
        if (Test-Path -LiteralPath $path) {
            $settings = (Read-Text $path | ConvertFrom-Json).policies.ExtensionSettings
            if ($null -ne $settings -and $null -ne $settings.PSObject.Properties['vitrina@local']) {
                $rule = $settings.PSObject.Properties['vitrina@local'].Value
                # Require scalar JSON types before comparing managed ownership values.
                if ($rule -isnot [pscustomobject] -or
                    $rule.installation_mode -isnot [string] -or
                    $rule.install_url -isnot [string] -or
                    $rule.updates_disabled -isnot [bool] -or
                    $rule.installation_mode -ne 'force_installed' -or
                    $rule.install_url -ne $installUri -or $rule.updates_disabled -ne $true) {
                    throw "Vitrina policy changed or is not owned by this installation: $path"
                }
                $ownedDeployment = $true
            }
        }
    }
    if (-not $ownedDeployment) {
        [pscustomobject]@{ Action = 'remove'; Profile = $profile; Removed = $false } | ConvertTo-Json
        return
    }
}
if ($Action -ne 'status') {
    if (-not $packageHash) { throw "Vitrina package is missing: $PackagePath" }
    if (-not (Test-Path -LiteralPath $browser)) { throw "Firefox Developer Edition is missing: $browser" }
    if ($running.Count -or $profileLocked) { throw 'Close Firefox Developer Edition before repairing or launching Vitrina.' }
    if ($Action -eq 'launch' -and (-not $preferencesReady -or -not $policyReady)) {
        throw 'Vitrina deployment is pending. Close Firefox Developer Edition, then run: vitrina repair'
    }
}
if ($Action -in @('repair', 'remove')) {
    $profileGuard = $null
    New-Item -ItemType Directory -Path $profile -Force | Out-Null
    try { $profileGuard = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
    catch { throw 'Close Firefox before repairing or launching Vitrina. The profile is in use or inaccessible.' }
    try {
        $utf8 = New-Object Text.UTF8Encoding($false)
        if ($Action -eq 'remove') {
            $writes = [ordered]@{}
            foreach ($path in @($policyPath, $activePolicy)) {
                if (-not (Test-Path -LiteralPath $path)) { continue }
                $document = Read-Text $path | ConvertFrom-Json
                $settings = $document.policies.ExtensionSettings
                if ($null -ne $settings -and $null -ne $settings.PSObject.Properties['vitrina@local']) {
                    $rule = $settings.PSObject.Properties['vitrina@local'].Value
                    # Ownership of all three managed values was checked per file above.
                    foreach ($field in @('installation_mode', 'install_url', 'updates_disabled')) {
                        $rule.PSObject.Properties.Remove($field)
                    }
                    if (@($rule.PSObject.Properties).Count -eq 0) {
                        $document.policies.ExtensionSettings.PSObject.Properties.Remove('vitrina@local')
                    }
                    $writes[$path] = $utf8.GetBytes(($document | ConvertTo-Json -Depth 50) + "`r`n")
                }
            }
            # Removing force-install policy alone does not uninstall an add-on.
            # Read browser metadata only to prove this exact file was installed
            # from our policy source. Never edit extensions.json or its caches.
            $metadataPath = Join-Path $profile 'extensions.json'
            if ((Test-Path -LiteralPath $target -PathType Leaf) -and (Test-Path -LiteralPath $metadataPath -PathType Leaf)) {
                $metadata = Read-Text $metadataPath | ConvertFrom-Json
                $ownedAddons = @($metadata.addons | Where-Object {
                    $_.id -is [string] -and $_.path -is [string] -and $_.sourceURI -is [string] -and
                    $_.id -eq 'vitrina@local' -and $_.path -and
                    [IO.Path]::GetFullPath($_.path) -eq [IO.Path]::GetFullPath($target) -and
                    $_.sourceURI -eq $installUri
                })
                if ($ownedAddons.Count -eq 1) {
                    if ((Get-Item -LiteralPath $target -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                        throw 'Refusing to remove a managed XPI that is a reparse point.'
                    }
                    $writes[$target] = $null
                }
            }
            Write-DeploymentTransaction $writes
            [pscustomobject]@{ Action = 'remove'; Profile = $profile; Removed = $true } | ConvertTo-Json
            return
        }
        $document = if (Test-Path -LiteralPath $policyPath) { Read-Text $policyPath | ConvertFrom-Json } else { [pscustomobject]@{} }
        if (Test-Path -LiteralPath $activePolicy) { Merge-MissingProperties $document (Read-Text $activePolicy | ConvertFrom-Json) }
        if (-not $document.policies) { $document | Add-Member -NotePropertyName policies -NotePropertyValue ([pscustomobject]@{}) -Force }
        $policies = $document.policies
        # Snapshot only the files this helper will replace, once per profile.
        # Publish the receipt last so an interrupted backup is never trusted.
        $backup = Join-Path $profile 'vitrina-deployment-backup'
        $receipt = Join-Path $backup 'original-files.json'
        if (-not (Test-Path -LiteralPath $receipt)) {
            if (Test-Path -LiteralPath $backup) { throw "Incomplete Vitrina deployment backup: $backup. Inspect it before retrying." }
            $stage = Join-Path $profile ('vb-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.tmp')
            $files = [ordered]@{ 'user.js' = $userJs; 'policies-persisted.json' = $policyPath; 'policies-active.json' = $activePolicy }
            $originalFiles = [ordered]@{}
            try {
                New-Item -ItemType Directory -Path $stage | Out-Null
                foreach ($name in $files.Keys) {
                    $exists = Test-Path -LiteralPath $files[$name] -PathType Leaf
                    $originalFiles[$name] = [ordered]@{ Path = $files[$name]; Existed = $exists }
                    if ($exists) { Copy-Item -LiteralPath $files[$name] -Destination (Join-Path $stage $name) }
                }
                [IO.File]::WriteAllText((Join-Path $stage 'original-files.json'), ($originalFiles | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
                Move-Item -LiteralPath $stage -Destination $backup
            } finally { if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force } }
        }

        $policies | Add-Member -NotePropertyName DisableAppUpdate -NotePropertyValue $true -Force
        if (-not $policies.Preferences) { $policies | Add-Member -NotePropertyName Preferences -NotePropertyValue ([pscustomobject]@{}) -Force }
        foreach ($key in $preferences.Keys) {
            $policies.Preferences | Add-Member -NotePropertyName $key -NotePropertyValue ([pscustomobject]@{ Value = ($preferences[$key] -eq 'true'); Status = 'locked' }) -Force
        }
        Set-VitrinaExtensionPolicy $policies $installUri
        $policyText = ($document | ConvertTo-Json -Depth 50) + "`r`n"
        $writes = [ordered]@{}
        if ($PackagePath -ne $stablePackage) { $writes[$stablePackage] = [IO.File]::ReadAllBytes($PackagePath) }
        foreach ($path in @($policyPath, $activePolicy)) {
            $writes[$path] = $utf8.GetBytes($policyText)
        }
        $writes[$userJs] = $utf8.GetBytes($text)
        Write-DeploymentTransaction $writes
        $preferencesReady = ((Read-Text $userJs) -ceq $text)
        $policyReady = (Test-VitrinaPolicy $policyPath $installUri) -and (Test-VitrinaPolicy $activePolicy $installUri)
    } finally { if ($profileGuard) { $profileGuard.Dispose() } }
}
if ($Action -eq 'launch') {
    Start-Process -FilePath $browser -ArgumentList ('-no-remote -profile "' + $profile + '"') | Out-Null
}
$needsRepair = (-not $packageHash -or -not $preferencesReady -or -not $policyReady -or -not (Test-Path -LiteralPath $browser))
[pscustomobject]@{
    Action = $Action
    ScoopRoot = $ScoopRoot
    Browser = $browser
    BrowserRunning = ($running.Count -gt 0)
    Profile = $profile
    ProfileLocked = $profileLocked
    PackagePath = $PackagePath
    PackageHash = $packageHash
    InstalledHash = $installedHash
    DeploymentMode = 'policy-only'
    StableSourceUri = $installUri
    ProfileXpiPresent = [bool]$installedHash
    RuntimeActive = $null
    RuntimeVerified = $false
    RuntimeLimitation = 'Policy and package state do not prove that Firefox has started Vitrina or that the add-on is active.'
    PolicyReady = $policyReady
    PreferencesReady = $preferencesReady
    NeedsRepair = $needsRepair
    PendingRepair = ($needsRepair -and ($running.Count -gt 0 -or $profileLocked))
} | ConvertTo-Json -Depth 30