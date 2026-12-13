# Standalone mocked tests: Windows PowerShell 5.1 and PowerShell 7, no Pester.
# No WSL installation, UAC prompt, Windows feature change, or reboot is performed.
$ErrorActionPreference = 'Stop'
$Library = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts/windows-wsl.ps1'
$TemporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ('algae wsl tests ' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $TemporaryRoot)
$script:Passed = 0
$script:Failed = 0

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Assert-Equal($Actual, $Expected, [string]$Message) {
    if ($Actual -ne $Expected) { throw "$Message (expected: $Expected; actual: $Actual)" }
}

function Assert-Throws([scriptblock]$Operation, [string]$Pattern) {
    $message = $null
    try { & $Operation | Out-Null } catch { $message = $_.Exception.Message }
    if ($null -eq $message) { throw "Expected an exception matching: $Pattern" }
    if ($message -notmatch $Pattern) { throw "Unexpected exception: $message" }
}

function New-TestState([bool]$Ready, [string]$Version = '', [int]$Status = 1) {
    $parsed = $null
    if ($Version) { $parsed = [version]$Version }
    return [pscustomobject]@{
        Path = 'mock-wsl.exe'; Version = $parsed; Ready = $Ready
        VersionExitCode = $(if ($Version) { 0 } else { 1 }); StatusExitCode = $Status
    }
}

function Run-Test([string]$Name, [scriptblock]$Body) {
    $script:CaseRoot = Join-Path $TemporaryRoot ([guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $script:CaseRoot)
    try {
        & {
            . $Library
            # Unmocked OS access is an immediate test failure, never an action.
            function Start-Process { throw 'Unmocked Start-Process is forbidden in tests.' }
            function Get-CimInstance { throw 'Unmocked CIM is forbidden in tests.' }
            function Get-WindowsOptionalFeature { throw 'Unmocked feature query is forbidden in tests.' }
            function Enable-WindowsOptionalFeature { throw 'Unmocked feature change is forbidden in tests.' }
            function Get-WslExecutable { throw 'Unmocked executable discovery is forbidden in tests.' }
            function Test-WslVirtualMachinePlatform { return $true }
            . $Body
        }
        $script:Passed++
        Write-Host "PASS $Name"
    } catch {
        $script:Failed++
        Write-Host "FAIL $Name : $($_.Exception.Message)" -ForegroundColor Red
    }
}

$EnsureMocks = {
    $script:StateCalls = 0
    $script:InstallerCalls = 0
    $script:InstallerExit = 0
    $script:BootId = 'boot-a'
    $script:States = @((New-TestState -Ready $false), (New-TestState -Ready $true -Version '2.6.1' -Status 0))
    function Get-WslBootId { return $script:BootId }
    function Get-WslState {
        $index = [Math]::Min($script:StateCalls, $script:States.Count - 1)
        $script:StateCalls++
        return $script:States[$index]
    }
    function Invoke-WslElevatedInstaller([string]$InstallerPath) {
        $script:InstallerCalls++
        Assert-True ($InstallerPath.EndsWith('install-wsl.ps1')) 'Wrong elevated helper path.'
        return $script:InstallerExit
    }
}

$InstallMocks = {
    . $EnsureMocks
    $script:Administrator = $true
    $script:Executable = 'mock-wsl.exe'
    $script:FeatureStates = @{ VirtualMachinePlatform = 'Enabled'; 'Microsoft-Windows-Subsystem-Linux' = 'Disabled' }
    $script:EnabledFeatures = @()
    $script:FeatureRestart = $false
    $script:SetupCommands = @()
    $script:SetupExit = 0
    function Test-WslAdministrator { return $script:Administrator }
    function Get-WslExecutable { return $script:Executable }
    function Get-WslFeatureState([string]$Name) { return $script:FeatureStates[$Name] }
    function Enable-WslFeature([string]$Name) {
        $script:EnabledFeatures += $Name
        return $script:FeatureRestart
    }
    function Invoke-WslSetupCommand([string]$Executable, [string[]]$Arguments) {
        $script:SetupCommands += ($Arguments -join ' ')
        return $script:SetupExit
    }
}

try {
    Run-Test 'PowerShell scripts parse without syntax errors' {
        $project = Split-Path -Parent $PSScriptRoot
        foreach ($name in @('windows-wsl.ps1', 'install-wsl.ps1', 'launch.ps1', 'windows-idle.ps1', 'idle-watch.ps1', 'windows-requirements.ps1', 'windows-shortcut.ps1', 'windows-preflight.ps1')) {
            $tokens = $null
            $parseErrors = $null
            [void][Management.Automation.Language.Parser]::ParseFile((Join-Path $project ('scripts/' + $name)), [ref]$tokens, [ref]$parseErrors)
            Assert-Equal $parseErrors.Count 0 "$name has parser errors."
        }
    }

    Run-Test 'Localized UTF16 WSL version and no user distro are accepted' {
        function Get-WslExecutable { return 'mock-wsl.exe' }
        $script:ProbeArguments = @()
        function Invoke-WslProbe([string]$Executable, [string[]]$Arguments) {
            $script:ProbeArguments += ($Arguments -join ' ')
            if ($Arguments[0] -eq '--version') {
                $text = "WSL versión: 2.6.1.0`nKernel version: 6.6.87.2`nWindows version: 10.0.26100.0"
                $text = ($text.ToCharArray() | ForEach-Object { [string]$_ + [char]0 }) -join ''
                return [pscustomobject]@{ ExitCode = 0; Output = $text }
            }
            return [pscustomobject]@{ ExitCode = 0; Output = 'Default Version: 2' }
        }
        $state = Get-WslState
        Assert-True $state.Ready 'Valid WSL package should be ready without a user distribution.'
        Assert-Equal $state.Version ([version]'2.6.1.0') 'Wrong package version parsed.'
        Assert-Equal ($script:ProbeArguments -join ',') '--version,--status' 'Only read-only version/status probes are expected.'
    }

    Run-Test 'Missing WSL executable returns unready without launching a process' {
        function Get-WslExecutable { return $null }
        function Invoke-WslProbe { throw 'A missing executable must not be probed.' }
        $state = Get-WslState
        Assert-True (-not $state.Ready) 'Missing WSL was considered ready.'
        Assert-True ($null -eq $state.Version) 'Missing WSL should not have a version.'
    }

    Run-Test 'Old package and failed status are unready' {
        function Get-WslExecutable { return 'mock-wsl.exe' }
        $script:VersionOutput = 'WSL version: 2.0.0'
        $script:StatusCode = 0
        function Invoke-WslProbe([string]$Executable, [string[]]$Arguments) {
            if ($Arguments[0] -eq '--version') { return [pscustomobject]@{ ExitCode = 0; Output = $script:VersionOutput } }
            return [pscustomobject]@{ ExitCode = $script:StatusCode; Output = '' }
        }
        Assert-True (-not (Get-WslState).Ready) 'Old WSL was considered ready.'
        $script:VersionOutput = 'WSL version: 2.6.1'
        $script:StatusCode = 1
        Assert-True (-not (Get-WslState).Ready) 'Failed status was considered ready.'
    }

    Run-Test 'Kernel or Windows version is not mistaken for WSL package version' {
        function Get-WslExecutable { return 'mock-wsl.exe' }
        function Invoke-WslProbe { return [pscustomobject]@{ ExitCode = 0; Output = "Kernel version: 6.6.1`nWindows version: 10.0.26100" } }
        $state = Get-WslState
        Assert-True (-not $state.Ready) 'An unrelated version was accepted.'
        Assert-True ($null -eq $state.Version) 'Unrelated version must not become the WSL version.'
    }

    Run-Test 'Disabled VMP blocks readiness and an unreadable query uses status' {
        function Get-WslExecutable { return 'mock-wsl.exe' }
        $script:PlatformState = $false
        function Test-WslVirtualMachinePlatform { return $script:PlatformState }
        function Invoke-WslProbe([string]$Executable, [string[]]$Arguments) {
            return [pscustomobject]@{ ExitCode = 0; Output = 'WSL version: 2.6.1' }
        }
        Assert-True (-not (Get-WslState).Ready) 'Installed package must not hide a disabled VMP feature.'
        $script:PlatformState = $null
        Assert-True (Get-WslState).Ready 'Unknown nonadmin feature state should fall back to WSL status.'
    }

    Run-Test 'Ready WSL skips administrator setup' {
        . $EnsureMocks
        $script:States = @((New-TestState -Ready $true -Version '2.6.1' -Status 0))
        Assert-Equal (Ensure-WSL -Root $script:CaseRoot) 0 'Ready state should succeed.'
        Assert-Equal $script:InstallerCalls 0 'Ready WSL must not trigger UAC.'
    }

    Run-Test 'Missing WSL invokes helper and verifies readiness afterward' {
        . $EnsureMocks
        Assert-Equal (Ensure-WSL -Root $script:CaseRoot) 0 'Successful automatic setup should continue.'
        Assert-Equal $script:InstallerCalls 1 'Expected one helper invocation.'
        Assert-Equal $script:StateCalls 2 'State must be rechecked after setup.'
    }

    Run-Test 'Installer failure is propagated before Docker' {
        . $EnsureMocks
        $script:InstallerExit = 5
        Assert-Throws { Ensure-WSL -Root $script:CaseRoot } '종료 5'
        Assert-Equal $script:StateCalls 1 'Failed installer must not be treated as success.'
    }

    Run-Test 'Successful installer with unready WSL is not accepted' {
        . $EnsureMocks
        $script:States = @((New-TestState -Ready $false))
        Assert-Throws { Ensure-WSL -Root $script:CaseRoot } '준비되지'
    }

    Run-Test 'Restart code creates marker and blocks a same-boot retry' {
        . $EnsureMocks
        $script:InstallerExit = 3010
        Assert-Equal (Ensure-WSL -Root $script:CaseRoot) 3010 'Restart must be returned.'
        $marker = Join-Path $script:CaseRoot '.runtime/wsl-restart.json'
        Assert-True (Test-Path -LiteralPath $marker) 'Restart marker was not created.'
        $data = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
        Assert-Equal $data.boot_id 'boot-a' 'Marker records the wrong boot.'
        Assert-Equal (Ensure-WSL -Root $script:CaseRoot) 3010 'Same boot must still require restart.'
        Assert-Equal $script:InstallerCalls 1 'Same-boot retry repeated installation.'
    }

    Run-Test 'A completed reboot clears marker and rechecks current state' {
        . $EnsureMocks
        $marker = Join-Path $script:CaseRoot '.runtime/wsl-restart.json'
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent $marker))
        '{"boot_id":"previous-boot"}' | Set-Content -LiteralPath $marker
        $script:States = @((New-TestState -Ready $true -Version '2.6.1' -Status 0))
        Assert-Equal (Ensure-WSL -Root $script:CaseRoot) 0 'Ready after reboot should continue.'
        Assert-True (-not (Test-Path -LiteralPath $marker)) 'Old reboot marker remains.'
        Assert-Equal $script:StateCalls 1 'State was not rechecked after reboot.'
        Assert-Equal $script:InstallerCalls 0 'Ready machine should not be reinstalled.'
    }

    Run-Test 'Elevated helper requires administrator rights' {
        . $InstallMocks
        $script:Administrator = $false
        Assert-Throws { Install-WslPrerequisites } '관리자'
        Assert-Equal $script:SetupCommands.Count 0 'Setup ran without administrator rights.'
    }

    Run-Test 'Fresh install requests WSL without an Ubuntu distribution' {
        . $InstallMocks
        Assert-Equal (Install-WslPrerequisites) 0 'Fresh WSL installation did not succeed.'
        Assert-Equal ($script:SetupCommands -join ',') '--install --no-distribution' 'Wrong fresh install command.'
        Assert-Equal $script:EnabledFeatures.Count 0 'Enabled VMP should not be modified.'
    }

    Run-Test 'Old and inbox WSL use update without distro conversion' {
        . $InstallMocks
        $script:States = @((New-TestState -Ready $false -Version '2.0.0' -Status 0), (New-TestState -Ready $true -Version '2.6.1' -Status 0))
        Assert-Equal (Install-WslPrerequisites) 0 'Old WSL update did not succeed.'
        Assert-Equal ($script:SetupCommands -join ',') '--update' 'Old package should update.'
        $script:StateCalls = 0
        $script:SetupCommands = @()
        $script:States = @((New-TestState -Ready $false -Status 0), (New-TestState -Ready $true -Version '2.6.1' -Status 0))
        Assert-Equal (Install-WslPrerequisites) 0 'Inbox WSL update did not succeed.'
        Assert-Equal ($script:SetupCommands -join ',') '--update' 'Inbox package should update.'
    }

    Run-Test 'Pending Windows feature returns restart without repeating setup' {
        . $InstallMocks
        $script:FeatureStates.VirtualMachinePlatform = 'EnablePending'
        Assert-Equal (Install-WslPrerequisites) 3010 'Pending feature requires a restart.'
        Assert-Equal $script:SetupCommands.Count 0 'Pending feature should not rerun package setup.'
        Assert-Equal $script:EnabledFeatures.Count 0 'Pending feature must not be enabled again.'
    }

    Run-Test 'Enabling VirtualMachinePlatform preserves restart requirement' {
        . $InstallMocks
        $script:FeatureStates.VirtualMachinePlatform = 'Disabled'
        $script:FeatureRestart = $true
        Assert-Equal (Install-WslPrerequisites) 3010 'Feature enablement restart was lost.'
        Assert-Equal ($script:EnabledFeatures -join ',') 'VirtualMachinePlatform' 'Unnecessary legacy WSL1 feature was enabled.'
        Assert-Equal ($script:SetupCommands -join ',') '--install --no-distribution' 'WSL package preparation should still run.'
    }

    Run-Test 'Missing wsl.exe can recover the inbox stub without forcing reboot' {
        . $InstallMocks
        $script:Executable = $null
        $script:FeatureRestart = $true
        Assert-Equal (Install-WslPrerequisites) 3010 'Missing stub recovery should request a restart.'
        Assert-Equal ($script:EnabledFeatures -join ',') 'Microsoft-Windows-Subsystem-Linux' 'Missing stub recovery used wrong feature.'
        Assert-Equal $script:SetupCommands.Count 0 'A missing executable was invoked.'
    }

    Run-Test 'Native setup restart and failure exit codes are preserved' {
        . $InstallMocks
        $script:SetupExit = 1641
        Assert-Equal (Install-WslPrerequisites) 3010 'Restart result must normalize to 3010.'
        $script:StateCalls = 0
        $script:SetupExit = 17
        Assert-Throws { Install-WslPrerequisites } '종료 17'
    }

    Run-Test 'Helper refuses successful package setup that remains unready' {
        . $InstallMocks
        $script:States = @((New-TestState -Ready $false))
        Assert-Throws { Install-WslPrerequisites } '준비되지'
    }

    Run-Test 'Feature enablement explicitly suppresses automatic reboot' {
        $script:NoRestartSeen = $false
        function Enable-WindowsOptionalFeature {
            param([switch]$Online, [string]$FeatureName, [switch]$All, [switch]$NoRestart, [string]$ErrorAction)
            $script:NoRestartSeen = $NoRestart.IsPresent
            return [pscustomobject]@{ RestartNeeded = $true }
        }
        Assert-True (Enable-WslFeature -Name VirtualMachinePlatform) 'Restart requirement was not returned.'
        Assert-True $script:NoRestartSeen 'Enable-WindowsOptionalFeature must use -NoRestart.'
    }

    Run-Test 'Only the WSL helper is elevated and UAC cancellation is reported' {
        $oldWindowsDirectory = $env:WINDIR
        $env:WINDIR = $script:CaseRoot
        $script:IsAdministrator = $false
        $script:CancelUac = $false
        $script:StartedParameters = $null
        function Test-WslAdministrator { return $script:IsAdministrator }
        function Start-Process {
            param([string]$FilePath, [string]$ArgumentList, [string]$WorkingDirectory, [switch]$Wait, [switch]$PassThru, [string]$Verb)
            if ($script:CancelUac) { throw 'The operation was canceled by the user.' }
            $script:StartedParameters = $PSBoundParameters
            return [pscustomobject]@{ ExitCode = 3010 }
        }
        try {
            $helper = Join-Path $script:CaseRoot 'folder with spaces/install-wsl.ps1'
            Assert-Equal (Invoke-WslElevatedInstaller -InstallerPath $helper) 3010 'Elevated helper exit code was lost.'
            Assert-Equal $script:StartedParameters.Verb 'RunAs' 'Unelevated launcher must request UAC for helper.'
            Assert-True $script:StartedParameters.Wait.IsPresent 'Launcher must wait for helper completion.'
            Assert-True ($script:StartedParameters.ArgumentList.Contains(('"{0}"' -f $helper))) 'Helper path with spaces was not quoted.'
            Assert-True (-not $script:StartedParameters.ArgumentList.Contains('launch.ps1')) 'Entire app launcher must not run elevated.'
            $script:IsAdministrator = $true
            Assert-Equal (Invoke-WslElevatedInstaller -InstallerPath $helper) 3010 'Already-elevated invocation failed.'
            Assert-True (-not $script:StartedParameters.ContainsKey('Verb')) 'Already-elevated process should not request UAC again.'
            $script:CancelUac = $true
            Assert-Throws { Invoke-WslElevatedInstaller -InstallerPath $helper } 'canceled|UAC'
        } finally { $env:WINDIR = $oldWindowsDirectory }
    }

    Run-Test 'Build logging retains native stdout stderr and the real exit code' {
        $project = Split-Path -Parent $PSScriptRoot
        $tokens = $null
        $parseErrors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $project 'scripts/launch.ps1'), [ref]$tokens, [ref]$parseErrors)
        $definition = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-ComposeBuild' }, $true)
        Assert-True ($null -ne $definition) 'Build logging function is missing.'
        . ([scriptblock]::Create($definition.Extent.Text))
        $Root = $script:CaseRoot
        $script:ComposeArgs = @('--project-directory', $Root, '-f', (Join-Path $Root 'compose.yaml'))
        function Say([string]$Message) { Write-Host $Message }
        $oldFailSetting = $env:TEST_FAIL_BUILD
        if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
            $fake = Join-Path $Root 'fake-docker.cmd'
            $body = @'
@echo off
echo Simulated build stdout
echo Arguments: %*
echo Simulated harmless build progress 1>&2
if "%TEST_FAIL_BUILD%"=="1" (
  echo ERROR: simulated first pip failure 1>&2
  exit /b 43
)
exit /b 0
'@
            [IO.File]::WriteAllText($fake, $body.Replace("`r`n", "`n").Replace("`n", "`r`n"), [Text.Encoding]::ASCII)
        } else {
            $fake = Join-Path $Root 'fake-docker'
            $body = @'
#!/bin/sh
printf 'Simulated build stdout\n'
printf 'Arguments: %s\n' "$*"
printf 'Simulated harmless build progress\n' >&2
if [ "$TEST_FAIL_BUILD" = 1 ]; then
  printf 'ERROR: simulated first pip failure\n' >&2
  exit 43
fi
exit 0
'@
            [IO.File]::WriteAllText($fake, $body.Replace("`r`n", "`n"))
            & /bin/chmod +x $fake
            Assert-Equal $LASTEXITCODE 0 'Could not make test executable runnable.'
        }
        $script:Docker = $fake
        try {
            $env:TEST_FAIL_BUILD = '0'
            Assert-Equal (Invoke-ComposeBuild) 0 'Harmless native stderr must not fail a successful build.'
            Assert-Equal $ErrorActionPreference 'Stop' 'Build must restore caller error preference.'
            $env:TEST_FAIL_BUILD = '1'
            Assert-Equal (Invoke-ComposeBuild) 43 'Build must preserve the native failure exit code.'
            $logs = @(Get-ChildItem -LiteralPath (Join-Path $Root '.runtime') -Filter 'build-*.log')
            Assert-Equal $logs.Count 2 'Repeated builds must retain separate logs.'
            $failureCount = 0
            foreach ($log in $logs) {
                $text = Get-Content -LiteralPath $log.FullName -Raw
                Assert-True ($text.Contains('Simulated build stdout')) 'Build stdout was lost.'
                Assert-True ($text.Contains('Simulated harmless build progress')) 'Build stderr was lost.'
                Assert-True ($text.Contains('--progress plain build app')) 'Build needs Compose global plain progress.'
                if ($text.Contains('ERROR: simulated first pip failure')) { $failureCount++ }
            }
            Assert-Equal $failureCount 1 'The first pip error must be retained in the failed build log.'
        } finally { $env:TEST_FAIL_BUILD = $oldFailSetting }
    }

    Run-Test 'Launcher gates Docker on start and never installs WSL for other actions' {
        # Execute the actual launch.ps1 top-level try/catch in a child process,
        # replacing its external operations with recording functions. The real
        # branch order, action switch, and exit statements stay unchanged.
        $project = Split-Path -Parent $PSScriptRoot
        $tokens = $null
        $parseErrors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $project 'scripts/launch.ps1'), [ref]$tokens, [ref]$parseErrors)
        $main = @($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })
        Assert-Equal $main.Count 1 'Expected one top-level launcher try/catch.'
        $prelude = @'
param([string]$Action, [string]$Root, [int]$WslCode, [int]$BuildCode = 0, [int]$CertificateFails = 0, [string]$CaMode = 'auto', [string]$IdleMinutes = '', [int]$ReporterFails = 0, [string]$Shortcut = '')
$ErrorActionPreference = 'Stop'
$env:ALGAE_NO_BROWSER = '1'
$lifecycleLock = $null
$script:RequirementsReport = $null
$script:CurrentBuildLog = $null
$script:Log = Join-Path $Root 'calls.txt'
[IO.File]::WriteAllText((Join-Path $Root 'VERSION'), '1.1.0')
function Record([string]$Text) { [IO.File]::AppendAllText($script:Log, ($Text + [Environment]::NewLine)) }
function Say([string]$Message) {}
function Show-WindowsRequirements { Record 'host-info'; return [pscustomobject]@{ CurrentBuildLogPath = $null } }
function Add-DockerRequirements { Record 'docker-info' }
function Confirm-EngineSettings {}
function Initialize-Hardware { return 'cpu' }
function Set-DeploymentCompose { Invoke-Compose config --quiet }
function Start-DeploymentOllama { Invoke-Compose up -d ollama }
function Confirm-DeploymentAccelerator {}
function Report-DeploymentFailure($Report, [string]$Phase, [string]$Message, [int]$ExitCode) { if ($null -ne $Report) { Record ('failure ' + $Phase + ' ' + $ExitCode); if ($ReporterFails) { throw 'Mock diagnostic failure' } } }
function Read-Setting([string]$Key, [string]$Fallback) { if ($Key -eq 'WINDOWS_CA_MODE' -and $CaMode) { return $CaMode }; if ($Key -eq 'IDLE_SHUTDOWN_MINUTES' -and $IdleMinutes) { return $IdleMinutes }; if ($Key -eq 'DESKTOP_SHORTCUT' -and $Shortcut) { return $Shortcut }; return $Fallback }
function Sync-DesktopShortcut([string]$Root, [string]$Setting) { Record ('shortcut ' + $Setting); return 'created' }
function Ensure-WSL([string]$Root) { Record 'wsl'; if ($WslCode -eq -1) { throw 'Mock WSL failure' }; return $WslCode }
function Enter-IdleLifecycleLock { Record 'lock'; return [pscustomobject]@{ Acquired = $true } }
function Exit-IdleLifecycleLock($Lock) { if ($null -ne $Lock) { Record 'unlock' } }
function Try-ActivateIdleRuntime { Record 'activate'; return $true }
function Start-IdleWatchdog([string]$Root, [string]$DockerExecutable, [string[]]$ComposeArguments, [int]$IdleMinutes) { if ($env:IDLE_SHUTDOWN_MINUTES -ne [string]$IdleMinutes) { throw 'Idle configuration and container environment disagree' }; if ($IdleMinutes -gt 0) { Record ('watch ' + $IdleMinutes) } }
function Ensure-Docker { Record 'docker' }
function Export-WindowsTrustedCertificates([string]$OutputDirectory, [string]$Mode) {
    Record ('certificates ' + $Mode)
    if ($CertificateFails) { throw 'Mock certificate export failure' }
    if (-not $OutputDirectory.EndsWith('certificates/generated') -and -not $OutputDirectory.EndsWith('certificates\generated')) { throw 'Wrong generated certificate directory' }
    return [pscustomobject]@{ Count = 1; BundleSha256 = 'test-bundle-fingerprint'; Directory = $OutputDirectory }
}
function Invoke-Compose { Record ('compose ' + ($args -join ' ')) }
function Invoke-ComposeBuild { if ($env:ALGAE_CA_BUNDLE_SHA256 -ne 'test-bundle-fingerprint') { throw 'Missing certificate bundle fingerprint' }; Record 'compose --progress plain build app'; return $BuildCode }
function Invoke-Docker { Record ('docker-command ' + ($args -join ' ')) }
function Test-Ready { return $true }
function Start-Process { throw 'External processes are forbidden in this launcher test.' }
'@
        $child = Join-Path $script:CaseRoot 'launcher-test.ps1'
        # The copied launcher text contains Korean. Windows PowerShell 5.1 reads a
        # BOM-less file as ANSI, where those bytes become quote characters, so keep
        # the BOM that the real launch.ps1 has.
        [IO.File]::WriteAllText($child, ($prelude + [Environment]::NewLine + $main[0].Extent.Text), (New-Object Text.UTF8Encoding $true))
        [IO.File]::WriteAllText((Join-Path $script:CaseRoot '.env'), '')
        $hostExecutable = (Get-Process -Id $PID).Path
        $scenarios = @(
            @{ Action = 'start'; Code = 0 },
            @{ Action = 'start'; Code = 3010 },
            @{ Action = 'start'; Code = -1 },
            @{ Action = 'start'; Code = 0; Build = 43 },
            @{ Action = 'start'; Code = 0; Build = 43; ReporterFails = 1 },
            @{ Action = 'start'; Code = 0; CertificateFails = 1 },
            @{ Action = 'start'; Code = 0; Mode = 'manual' },
            @{ Action = 'start'; Code = 0; Idle = '0' },
            @{ Action = 'start'; Code = 0; Idle = '10081' },
            @{ Action = 'start'; Code = 0; Shortcut = '0' },
            @{ Action = 'start'; Code = 0; Shortcut = 'yes' },
            @{ Action = 'stop'; Code = -1 },
            @{ Action = 'status'; Code = -1 },
            @{ Action = 'logs'; Code = -1 },
            @{ Action = 'doctor'; Code = -1 }
        )
        foreach ($scenario in $scenarios) {
            $log = Join-Path $script:CaseRoot 'calls.txt'
            [IO.File]::WriteAllText($log, '')
            $arguments = @('-NoLogo', '-NoProfile', '-File', $child, '-Action', $scenario.Action, '-Root', $script:CaseRoot,
                '-WslCode', $scenario.Code, '-BuildCode', [int]$scenario.Build, '-CertificateFails', [int]$scenario.CertificateFails,
                '-ReporterFails', [int]$scenario.ReporterFails)
            # Windows PowerShell 5.1 drops empty-string arguments to native programs,
            # which shifts the following parameters. Pass optional values only when set.
            $optional = [ordered]@{ CaMode = $scenario.Mode; IdleMinutes = $scenario.Idle; Shortcut = $scenario.Shortcut }
            foreach ($name in $optional.Keys) { if ($optional[$name]) { $arguments += @("-$name", [string]$optional[$name]) } }
            & $hostExecutable @arguments | Out-Null
            $code = $LASTEXITCODE
            $allCalls = @(Get-Content -LiteralPath $log)
            $calls = @($allCalls | Where-Object { $_ -notin @('lock', 'unlock', 'host-info', 'docker-info') -and -not $_.StartsWith('failure ') -and -not $_.StartsWith('shortcut ') })
            if ($scenario.Idle -eq '10081' -or $scenario.Shortcut -eq 'yes') {
                Assert-True ($code -ne 0) 'Invalid idle or shortcut configuration was accepted.'
                Assert-Equal $allCalls.Count 0 'Invalid configuration should stop before host changes.'
                continue
            }
            $shortcutCalls = @($allCalls | Where-Object { $_.StartsWith('shortcut ') })
            if (($scenario.Action -eq 'start' -and $scenario.Code -eq 0) -or $scenario.Action -eq 'stop') {
                Assert-True ($allCalls -contains 'lock') 'START/STOP must share the lifecycle lock with automatic shutdown.'
                Assert-True ($allCalls -contains 'unlock') 'The lifecycle lock was not released on exit.'
                Assert-True ([array]::IndexOf($allCalls, 'lock') -lt [array]::IndexOf($allCalls, 'docker')) 'Docker changes must occur while the lock is held.'
            }
            if ($scenario.Action -eq 'start') {
                Assert-True ([array]::IndexOf($allCalls, 'host-info') -lt [array]::IndexOf($allCalls, 'wsl')) 'Host requirements must appear before WSL installation.'
                Assert-Equal $calls[0] 'wsl' 'WSL must be checked before Docker.'
                $expectedShortcut = '1'
                if ($scenario.Shortcut) { $expectedShortcut = $scenario.Shortcut }
                Assert-Equal ($shortcutCalls -join ',') ('shortcut ' + $expectedShortcut) 'START must sync the Desktop shortcut once with the .env setting.'
                Assert-True ([array]::IndexOf($allCalls, ('shortcut ' + $expectedShortcut)) -lt [array]::IndexOf($allCalls, 'wsl')) 'The shortcut must exist before a WSL restart can stop START.'
                if ($scenario.Code -eq 0 -and [int]$scenario.Build -eq 0 -and [int]$scenario.CertificateFails -eq 0) {
                    Assert-Equal $code 0 'Successful WSL setup should allow app startup.'
                    Assert-Equal $calls[1] 'docker' 'Docker should follow successful WSL readiness.'
                    $expectedMode = 'auto'
                    if ($scenario.Mode) { $expectedMode = $scenario.Mode }
                    Assert-Equal $calls[2] ('certificates ' + $expectedMode) 'Certificate export should follow Docker and precede build.'
                    Assert-True ([array]::IndexOf($allCalls, 'docker-info') -gt [array]::IndexOf($allCalls, 'docker')) 'Docker allocation must be measured after Docker is ready.'
                    $runs = @($calls | Where-Object { $_.StartsWith('compose run ') })
                    Assert-Equal $runs.Count 2 'START should start exactly two one-off containers (assets, models).'
                    Assert-True ($runs[0].EndsWith('/opt/deploy/bootstrap.py prepare-assets --measure-resources')) 'Resource measurement must share the asset container.'
                    Assert-True ($calls -contains 'activate') 'Explicit START must rearm the runtime, including disabled mode.'
                    if ($scenario.Idle -eq '0') {
                        Assert-True (-not (($calls -join ',').Contains('watch '))) 'Disabled automatic shutdown spawned a monitor.'
                    } else {
                        Assert-True ($calls -contains 'watch 30') 'The default 30-minute monitor was not armed.'
                    }
                } elseif ([int]$scenario.CertificateFails -ne 0) {
                    Assert-True ($code -ne 0) 'Certificate export failure must stop startup.'
                    Assert-Equal $calls.Count 3 'Failed certificate validation must block the build.'
                } elseif ([int]$scenario.Build -ne 0) {
                    Assert-Equal $code 43 'Build failure exit code must reach the launcher caller.'
                    Assert-True (-not (($calls -join ',').Contains('prepare-assets'))) 'Failed build must stop before preparing assets.'
                    Assert-True ($allCalls -contains 'failure build 43') 'Failed builds must produce a diagnosis with the original exit code.'
                    Assert-True ([array]::IndexOf($allCalls, 'unlock') -lt [array]::IndexOf($allCalls, 'failure build 43')) 'A resource dialog must not hold the lifecycle lock.'
                } else {
                    Assert-True ($code -ne 0) 'Restart/failure must stop startup.'
                    Assert-Equal $calls.Count 1 'Docker was called despite WSL restart/failure.'
                }
            } else {
                Assert-Equal $code 0 'Non-start operation should not need WSL installation.'
                Assert-True (-not ($calls -contains 'wsl')) 'A non-start operation called WSL setup.'
                Assert-True (-not (($calls -join ',').Contains('certificates '))) 'A non-start operation exported certificates.'
                Assert-Equal $shortcutCalls.Count 0 'A non-start operation changed the Desktop shortcut.'
                Assert-Equal $calls[0] 'docker' 'Non-start command should proceed to Docker.'
            }
        }
    }
} finally {
    Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force
}

Write-Host "`nWSL tests: $script:Passed passed, $script:Failed failed."
if ($script:Failed -ne 0) { exit 1 }
exit 0
