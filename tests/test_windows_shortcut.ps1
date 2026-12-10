# Mocked Desktop shortcut tests. No real shortcut or COM object is created.
$ErrorActionPreference = 'Stop'
$Project = Split-Path -Parent $PSScriptRoot
$Library = Join-Path $Project 'scripts/windows-shortcut.ps1'
$TemporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ('algae shortcut tests ' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $TemporaryRoot)
$script:Passed = 0
$script:Failed = 0

function Assert-True([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Assert-Equal($Actual, $Expected, [string]$Message) { if ($Actual -ne $Expected) { throw "$Message (expected: $Expected; actual: $Actual)" } }

function Run-Test([string]$Name, [scriptblock]$Body) {
    $script:CaseRoot = Join-Path $TemporaryRoot ([guid]::NewGuid().ToString('N'))
    $script:Deployment = Join-Path $script:CaseRoot 'deploy folder'
    $script:Desktop = Join-Path $script:CaseRoot 'Desktop'
    [void](New-Item -ItemType Directory -Path (Join-Path $script:Deployment 'assets'))
    [void](New-Item -ItemType Directory -Path $script:Desktop)
    [IO.File]::WriteAllBytes((Join-Path (Join-Path $script:Deployment 'assets') 'ALGENT.ico'), [byte[]](0, 0, 1, 0))
    $script:Saves = @()
    $script:SaveFails = $false
    try {
        & {
            . $Library
            function Get-AlgaeDesktopDirectory { return $script:Desktop }
            function Save-AlgaeShortcut([string]$Path, [string]$Target, [string]$WorkingDirectory, [string]$Icon) {
                if ($script:SaveFails) { throw 'Mock COM failure' }
                $script:Saves += [pscustomobject]@{ Path = $Path; Target = $Target; WorkingDirectory = $WorkingDirectory; Icon = $Icon }
                [IO.File]::WriteAllText($Path, 'mock shortcut')
            }
            & $Body
        }
        $script:Passed++
        Write-Host "PASS $Name"
    } catch {
        $script:Failed++
        Write-Host "FAIL $Name :: $($_.Exception.Message)" -ForegroundColor Red
    }
}

function Get-Marker { return Join-Path (Join-Path $script:Deployment '.runtime') 'desktop-shortcut.txt' }
function Get-LegacyLink { return Join-Path $script:Desktop ((New-Object string (,[char[]](0xC870, 0xB958, 0x20, 0xAD00, 0xB9AC))) + ' Agent.lnk') }
function Get-Link { return Join-Path $script:Desktop $script:AlgaeShortcutFileName }

try {
    Run-Test 'Library keeps its ALGENT shortcut name under Windows PowerShell 5.1' {
        $bytes = [IO.File]::ReadAllBytes($Library)
        Assert-True ($bytes.Length -gt 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) 'windows-shortcut.ps1 needs a UTF-8 BOM.'
        Assert-Equal $script:AlgaeShortcutFileName 'ALGENT.lnk' 'Shortcut name was decoded incorrectly.'
    }

    Run-Test 'First START creates a shortcut to START.bat with the icon' {
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment -Setting '1') 'created' 'First run result'
        Assert-Equal $script:Saves.Count 1 'Shortcut save count'
        $save = $script:Saves[0]
        Assert-Equal $save.Path (Get-Link) 'Shortcut path'
        Assert-Equal $save.Target (Join-Path $script:Deployment 'START.bat') 'Shortcut target'
        Assert-Equal $save.WorkingDirectory $script:Deployment 'Working directory'
        Assert-Equal $save.Icon (Join-Path (Join-Path $script:Deployment 'assets') 'ALGENT.ico') 'Icon path'
        Assert-Equal ([IO.File]::ReadAllText((Get-Marker))) (Get-Link) 'Marker must record the created shortcut.'
    }

    Run-Test 'A portable installation opens the branded executable' {
        $launcher = Join-Path $script:Deployment 'ALGENT.exe'
        [IO.File]::WriteAllBytes($launcher, [byte[]](77, 90))
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'created' 'Packaged run result'
        Assert-Equal $script:Saves[0].Target $launcher 'Executable target'
    }

    Run-Test 'An existing shortcut from the previous release is renamed' {
        $legacy = Get-LegacyLink
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent (Get-Marker)))
        [IO.File]::WriteAllText((Get-Marker), $legacy)
        [IO.File]::WriteAllText($legacy, 'mock legacy shortcut')
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'updated' 'Migrated shortcut result'
        Assert-True (-not (Test-Path -LiteralPath $legacy)) 'Old shortcut still present.'
        Assert-Equal ([IO.File]::ReadAllText((Get-Marker))) (Get-Link) 'Marker after migration'
    }

    Run-Test 'A deleted legacy shortcut stays deleted after upgrading' {
        $legacy = Get-LegacyLink
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent (Get-Marker)))
        [IO.File]::WriteAllText((Get-Marker), $legacy)
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'removed-by-user' 'Legacy deletion result'
        Assert-Equal $script:Saves.Count 0 'Deleted shortcut was recreated.'
    }

    Run-Test 'Later STARTs rewrite the existing shortcut for a moved folder' {
        [void](Sync-DesktopShortcut -Root $script:Deployment)
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'updated' 'Second run result'
        Assert-Equal $script:Saves.Count 2 'Existing shortcut must be refreshed.'
    }

    Run-Test 'A shortcut the user deleted is not recreated' {
        [void](Sync-DesktopShortcut -Root $script:Deployment)
        Remove-Item -LiteralPath (Get-Link)
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'removed-by-user' 'Deleted shortcut result'
        Assert-Equal $script:Saves.Count 1 'Deleted shortcut was recreated.'
        Assert-True (-not (Test-Path -LiteralPath (Get-Link))) 'Deleted shortcut came back.'
    }

    Run-Test 'A changed Desktop folder receives a new shortcut' {
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent (Get-Marker)))
        [IO.File]::WriteAllText((Get-Marker), (Join-Path (Join-Path $script:CaseRoot 'OldDesktop') $script:AlgaeShortcutFileName))
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'created' 'Redirected Desktop result'
        Assert-Equal $script:Saves.Count 1 'Shortcut was not created on the current Desktop.'
    }

    Run-Test 'DESKTOP_SHORTCUT=0 leaves the Desktop untouched' {
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment -Setting '0') 'disabled' 'Disabled result'
        Assert-Equal $script:Saves.Count 0 'Disabled setting saved a shortcut.'
        Assert-True (-not (Test-Path -LiteralPath (Get-Marker))) 'Disabled setting wrote a marker.'
    }

    Run-Test 'Shortcut failure warns without stopping START' {
        $script:SaveFails = $true
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'failed' 'Failure result'
        Assert-True (-not (Test-Path -LiteralPath (Get-Marker))) 'Failed save wrote a marker.'
    }

    Run-Test 'Missing Desktop folder is skipped' {
        Remove-Item -LiteralPath $script:Desktop
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'no-desktop' 'Missing Desktop result'
        Assert-Equal $script:Saves.Count 0 'Shortcut saved without a Desktop.'
    }

    Run-Test 'Missing icon keeps the default icon instead of a broken path' {
        Remove-Item -LiteralPath (Join-Path (Join-Path $script:Deployment 'assets') 'ALGENT.ico')
        Assert-Equal (Sync-DesktopShortcut -Root $script:Deployment) 'created' 'Missing icon result'
        Assert-Equal $script:Saves[0].Icon '' 'A missing icon path was written to the shortcut.'
    }
} finally {
    Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force
}

Write-Host "`nShortcut tests: $script:Passed passed, $script:Failed failed."
if ($script:Failed -ne 0) { exit 1 }
exit 0
