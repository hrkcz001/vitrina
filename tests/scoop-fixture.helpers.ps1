#Requires -Version 5.1
# Test-only helpers. Never load these from the production package.
function Assert-ScoopResult([int]$ExitCode, [string]$Text, [switch]$Failure) {
    $plain = [regex]::Replace($Text, ([char]27 + '\[[0-9;]*m'), '')
    $hasError = $plain -match '(?m)^ERROR\b'
    if ($Failure) {
        if ($ExitCode -eq 0 -and -not $hasError) { throw 'Expected Scoop failure, but the command succeeded.' }
    } elseif ($ExitCode -ne 0 -or $hasError) { throw "Scoop failed (exit code $ExitCode; ERROR output: $hasError)." }
}
function Remove-ScoopFixture([string]$Path) {
    $scratch = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'hermes\cache\scratch')).TrimEnd('\')
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ((Split-Path $full -Parent) -ine $scratch -or (Split-Path $full -Leaf) -notmatch '^vitrina-scoop-[a-f0-9]{32}$') {
        throw "Refusing cleanup outside a direct, named Vitrina Scoop scratch fixture: $full"
    }
    if (-not (Test-Path -LiteralPath $full)) { return }
    if (([IO.File]::GetAttributes($full) -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "Refusing a reparse-point fixture root: $full"
    }
    function Remove-FixtureItem([IO.FileSystemInfo]$Item) {
        $attributes = $Item.Attributes
        if (($attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            # Scoop marks junctions read-only. /L changes the link, NOT its target.
            if (($attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                & "$env:SystemRoot\System32\attrib.exe" '-R' '/L' $Item.FullName
                if ($LASTEXITCODE -ne 0) { throw "Cannot clear fixture link's read-only flag: $($Item.FullName)" }
            }
            if (($attributes -band [IO.FileAttributes]::Directory) -ne 0) { [IO.Directory]::Delete($Item.FullName, $false) }
            else { [IO.File]::Delete($Item.FullName) }
            return
        }
        if (($attributes -band [IO.FileAttributes]::Directory) -ne 0) {
            foreach ($child in $Item.GetFileSystemInfos()) { Remove-FixtureItem $child }
            [IO.File]::SetAttributes($Item.FullName, [IO.FileAttributes]::Directory)
            [IO.Directory]::Delete($Item.FullName, $false)
        } else {
            [IO.File]::SetAttributes($Item.FullName, [IO.FileAttributes]::Normal)
            [IO.File]::Delete($Item.FullName)
        }
    }
    # Enumerate one level at a time; never recurse through a junction or symlink.
    Remove-FixtureItem (New-Object IO.DirectoryInfo($full))
}
