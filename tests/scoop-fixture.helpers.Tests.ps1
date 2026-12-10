#Requires -Version 5.1
# Regression checks for the isolated Scoop fixture's test-only helpers.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scoop-fixture.helpers.ps1')
function Assert($Condition, $Message) { if (-not $Condition) { throw $Message } }
function Assert-Throws($Action, $Message) {
    $threw = $false
    try { & $Action } catch { $threw = $true }
    Assert $threw $Message
}
Assert-ScoopResult 0 'Installed successfully.'
Assert-ScoopResult 1 'Failed.' -Failure
Assert-ScoopResult 0 "ERROR Download failed." -Failure
Assert-Throws { Assert-ScoopResult 0 "Downloading...`nERROR Download failed." } 'Zero-exit ERROR output must fail.'
$ansi = [char]27
Assert-Throws { Assert-ScoopResult 0 "${ansi}[31mERROR${ansi}[0m Download failed." } 'ANSI-colored ERROR output must fail.'
Assert-Throws { Assert-ScoopResult 1 'No ERROR line.' } 'Nonzero exit must fail.'
Assert-Throws { Assert-ScoopResult 0 'Installed successfully.' -Failure } 'Expected failure must reject success.'
Write-Host 'PASS Scoop exit-code and ERROR-output guards'

$scratch = Join-Path $env:LOCALAPPDATA 'hermes\cache\scratch'
$fixture = Join-Path $scratch ('vitrina-scoop-' + [guid]::NewGuid().ToString('N'))
$outside = Join-Path $scratch ('vitrina-cleanup-sentinel-' + [guid]::NewGuid().ToString('N'))
try {
    New-Item -ItemType Directory -Path $fixture, $outside | Out-Null
    [IO.File]::WriteAllText((Join-Path $outside 'keep.txt'), 'Do not traverse the junction.')
    $outsideAttributes = [IO.File]::GetAttributes($outside)
    $link = Join-Path $fixture 'external junction'
    New-Item -ItemType Junction -Path $link -Target $outside | Out-Null
    # Scoop marks its current and persist junctions read-only on the LINK.
    & "$env:SystemRoot\System32\attrib.exe" '+R' '/L' $link
    Assert ($LASTEXITCODE -eq 0) 'Could not reproduce a read-only Scoop junction.'
    Assert (([IO.File]::GetAttributes($link) -band [IO.FileAttributes]::ReadOnly) -ne 0) 'The junction itself must be read-only.'
    $missingTarget = Join-Path $fixture 'missing target'
    New-Item -ItemType Directory -Path $missingTarget | Out-Null
    New-Item -ItemType Junction -Path (Join-Path $fixture 'dangling junction') -Target $missingTarget | Out-Null
    [IO.Directory]::Delete($missingTarget)
    $readOnly = Join-Path $fixture 'read-only.txt'
    [IO.File]::WriteAllText($readOnly, 'fixture')
    [IO.File]::SetAttributes($readOnly, [IO.FileAttributes]::ReadOnly)
    Assert-Throws { Remove-ScoopFixture $outside } 'Cleanup must refuse a non-fixture path.'
    Assert-Throws { Remove-ScoopFixture $link } 'Cleanup must refuse a nested junction as its root.'
    Remove-ScoopFixture $fixture
    Assert (-not (Test-Path -LiteralPath $fixture)) 'Cleanup must remove the fixture.'
    Assert ([IO.File]::ReadAllText((Join-Path $outside 'keep.txt')) -ceq 'Do not traverse the junction.') 'Cleanup followed a junction outside its root.'
    Assert ([IO.File]::GetAttributes($outside) -eq $outsideAttributes) 'Cleanup changed the junction target attributes.'
    Remove-ScoopFixture $fixture # Missing fixtures are safe and idempotent.
    Write-Host 'PASS junction-safe cleanup, external sentinel, dangling junction, read-only file, scope guard, idempotence'
} finally {
    if (Test-Path -LiteralPath $fixture) { Remove-ScoopFixture $fixture }
    if (Test-Path -LiteralPath $outside) { Remove-Item -LiteralPath $outside -Recurse -Force }
}
