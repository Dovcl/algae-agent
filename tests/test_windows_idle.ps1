# Mocked host-watchdog tests. No Docker containers are started or stopped.
$ErrorActionPreference = 'Stop'
$Library = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts/windows-idle.ps1'
$TemporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ('algae idle tests ' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $TemporaryRoot)
$script:Passed = 0
$script:Failed = 0

function Assert-True([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Assert-Equal($Actual, $Expected, [string]$Message) { if ($Actual -ne $Expected) { throw "$Message (expected: $Expected; actual: $Actual)" } }
function Assert-Throws([scriptblock]$Body, [string]$Pattern) {
    $message = $null
    try { & $Body | Out-Null } catch { $message = $_.Exception.Message }
    if ($null -eq $message -or $message -notmatch $Pattern) { throw "Expected '$Pattern', got: $message" }
}
function New-Snapshot([string]$Id, [string]$StartedAt, [string]$Service) {
    return [pscustomobject]@{
        Id = $Id
        State = [pscustomobject]@{ Running = $true; Restarting = $false; StartedAt = $StartedAt }
        Config = [pscustomobject]@{ Labels = [pscustomobject]@{ 'com.docker.compose.project' = 'algae-test'; 'com.docker.compose.service' = $Service } }
    }
}
function Run-Test([string]$Name, [scriptblock]$Body) {
    $script:CaseRoot = Join-Path $TemporaryRoot ([guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $script:CaseRoot)
    $script:Configuration = [pscustomobject]@{
        Root = $script:CaseRoot; DockerExecutable = 'mock-docker'; DockerContext = 'test-context'
        AppId = ('a' * 64); OllamaId = ('b' * 64); Instance = ('c' * 32)
        AppStartedAt = '2026-12-04T10:00:00.123Z'; OllamaStartedAt = '2026-12-04T09:59:00.456Z'; Project = 'algae-test'
        Claimed = $false; Confirmed = $false; StopIssued = $false; PollSeconds = 15
    }
    $script:App = New-Snapshot $script:Configuration.AppId $script:Configuration.AppStartedAt 'app'
    $script:Ollama = New-Snapshot $script:Configuration.OllamaId $script:Configuration.OllamaStartedAt 'ollama'
    $script:ProbeCode = 0; $script:ConfirmCode = 10; $script:StopCode = 0
    $script:LockAvailable = $true; $script:Released = 0; $script:Snapshots = 0
    $script:Calls = @(); $script:ChangeAfterProbe = $false; $script:PartialStop = $false
    try {
        & {
            . $Library
            function Enter-IdleLifecycleLock { if ($script:LockAvailable) { return [pscustomobject]@{ Acquired = $true } }; return $null }
            function Exit-IdleLifecycleLock { $script:Released++ }
            function Get-IdleContainerSnapshot($Configuration, [string]$Id) {
                $script:Snapshots++
                if ($Id -eq $script:Configuration.AppId) { return $script:App }
                if ($Id -eq $script:Configuration.OllamaId) { return $script:Ollama }
                throw 'Unexpected container ID.'
            }
            function Invoke-IdleNative([string]$DockerExecutable, [string[]]$Arguments) {
                if (($Arguments -join ' ') -eq 'context show') { return [pscustomobject]@{ ExitCode = 0; Output = 'desktop-linux' } }
                throw 'Unmocked native Docker access is forbidden.'
            }
            function Invoke-IdleDocker($Configuration, [string[]]$Arguments) {
                $script:Calls += ($Arguments -join '|')
                if ($Arguments[0] -eq 'compose') {
                    $id = $script:Configuration.AppId
                    if ($Arguments[-1] -eq 'ollama') { $id = $script:Configuration.OllamaId }
                    return [pscustomobject]@{ ExitCode = 0; Output = $id }
                }
                if ($Arguments[0] -eq 'exec') {
                    if ($Arguments[4] -eq 'instance') { return [pscustomobject]@{ ExitCode = 0; Output = $script:Configuration.Instance } }
                    if ($Arguments[4] -eq 'probe') {
                        if ($script:ChangeAfterProbe) { $script:App.State.StartedAt = 'new-instance-start' }
                        return [pscustomobject]@{ ExitCode = $script:ProbeCode; Output = 'mock probe result' }
                    }
                    if ($Arguments[4] -eq 'confirm') { return [pscustomobject]@{ ExitCode = $script:ConfirmCode; Output = 'mock confirmation result' } }
                }
                if ($Arguments[0] -eq 'stop') {
                    if ($script:PartialStop) { $script:App.State.Running = $false }
                    return [pscustomobject]@{ ExitCode = $script:StopCode; Output = 'mock stop result' }
                }
                throw 'Unexpected Docker command.'
            }
            function Start-Process { throw 'Unmocked child process creation is forbidden.' }
            . $Body
        }
        $script:Passed++
        Write-Host "PASS $Name"
    } catch {
        $script:Failed++
        Write-Host "FAIL $Name : $($_.Exception.Message)" -ForegroundColor Red
    }
}

try {
    Run-Test 'Busy runtime never triggers a stop' {
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'wait' 'Busy app should continue running.'
        Assert-Equal $script:Calls.Count 1 'Busy app should only be probed.'
        Assert-Equal $script:Released 1 'Lifecycle lock was not released.'
    }
    Run-Test 'Claim and confirmation stop exactly the captured containers' {
        $script:ProbeCode = 10
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stopped' 'Idle claim should stop both services.'
        Assert-Equal $script:Calls.Count 3 'Expected probe, confirm, and stop.'
        Assert-Equal $script:Calls[-1] ('stop|--time|30|' + $script:Configuration.AppId + '|' + $script:Configuration.OllamaId) 'Stop must address exact IDs, never project-wide names.'
        Assert-True $script:Configuration.Confirmed 'Stop was issued without confirmation.'
    }
    Run-Test 'START lock contention defers the watcher without Docker access' {
        $script:LockAvailable = $false
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'wait' 'Concurrent START must defer idle shutdown.'
        Assert-Equal $script:Snapshots 0 'Watcher inspected containers while START held the lock.'
        Assert-Equal $script:Calls.Count 0 'Watcher ran Docker while START held the lock.'
    }
    Run-Test 'A restarted or relabeled container invalidates the old monitor' {
        $script:App.State.StartedAt = 'restarted'
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stale' 'Changed StartedAt must invalidate the monitor.'
        $script:App.State.StartedAt = $script:Configuration.AppStartedAt
        $script:Ollama.Config.Labels.'com.docker.compose.project' = 'unrelated-project'
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stale' 'Unrelated labels must invalidate the monitor.'
        Assert-Equal $script:Calls.Count 0 'Stale identity triggered a Docker operation.'
    }
    Run-Test 'Identity changes after a claim block the stop' {
        $script:ProbeCode = 10
        $script:ChangeAfterProbe = $true
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stale' 'Identity must be checked again after claiming.'
        Assert-Equal $script:Calls.Count 1 'A changed identity reached confirmation or stop.'
    }
    Run-Test 'Duplicate, stale, and disabled monitors never stop containers' {
        $script:ProbeCode = 20
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stale' 'An already-claimed instance should not be stopped by a second watcher.'
        $script:ProbeCode = 21
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'disabled' 'Disabled runtime should end the monitor.'
        Assert-True (-not (($script:Calls -join ',').Contains('stop|'))) 'A rejected claim caused a stop.'
    }
    Run-Test 'Probe errors and failed confirmations never trigger a stop' {
        $script:ProbeCode = 1
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'error' 'Probe failure should be retried.'
        $script:ProbeCode = 10
        $script:ConfirmCode = 20
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stale' 'Stale confirmation must end the watcher.'
        Assert-True (-not (($script:Calls -join ',').Contains('stop|'))) 'Unconfirmed idle state triggered a stop.'
    }
    Run-Test 'A transient confirmation error retains ownership for a safe retry' {
        $script:ProbeCode = 10
        $script:ConfirmCode = 1
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'error' 'Confirmation errors must not stop immediately.'
        $script:ConfirmCode = 10
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stopped' 'Claim owner must be able to retry confirmation.'
        Assert-Equal @($script:Calls | Where-Object { $_.Contains('|probe|') }).Count 1 'Retry must not lose its claim by probing again.'
    }
    Run-Test 'A partially completed stop retries only the same container generation' {
        $script:ProbeCode = 10
        $script:StopCode = 1
        $script:PartialStop = $true
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'error' 'Partial stop should be retried.'
        $script:StopCode = 0
        Assert-Equal (Invoke-IdleWatchCycle $script:Configuration) 'stopped' 'Remaining Ollama should be stopped on retry.'
        Assert-Equal @($script:Calls | Where-Object { $_.StartsWith('stop|') }).Count 2 'Expected a retry of the exact stop command.'
        Assert-Equal @($script:Calls | Where-Object { $_.Contains('|confirm|') }).Count 1 'Already stopped app should not need a second exec confirmation.'
    }
    Run-Test 'Disabled configuration starts no child process or Docker command' {
        Start-IdleWatchdog -Root $script:CaseRoot -DockerExecutable 'mock' -ComposeArguments @() -IdleMinutes 0
        Assert-Equal $script:Calls.Count 0 'Disabled shutdown should not inspect Docker.'
    }
    Run-Test 'Detached monitor captures identity and reports a failed spawn' {
        $oldWindir = $env:WINDIR; $oldContext = $env:DOCKER_CONTEXT; $oldHost = $env:DOCKER_HOST
        $env:WINDIR = $script:CaseRoot; $env:DOCKER_CONTEXT = ''; $env:DOCKER_HOST = ''
        [void](New-Item -ItemType Directory -Path (Join-Path $script:CaseRoot 'scripts'))
        [IO.File]::WriteAllText((Join-Path $script:CaseRoot 'scripts/idle-watch.ps1'), '# mocked child')
        $script:SpawnFailure = $false
        function Start-Process {
            param([string]$FilePath, [string]$ArgumentList, [string]$WorkingDirectory, [string]$WindowStyle,
                [string]$RedirectStandardOutput, [string]$RedirectStandardError, [switch]$PassThru, [switch]$Wait, [switch]$NoNewWindow)
            Assert-Equal $WindowStyle 'Hidden' 'Watchdog should run independently in a hidden process.'
            Assert-True (-not $Wait.IsPresent -and -not $NoNewWindow.IsPresent) 'Watchdog must not be attached to the START window.'
            Assert-True ($RedirectStandardOutput -ne $RedirectStandardError) 'Output/error redirection files must differ.'
            if ($ArgumentList -notmatch '-ConfigurationPath "([^"]+)"') { throw 'Configuration path was not safely quoted.' }
            $path = $Matches[1]
            $captured = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
            Assert-Equal $captured.Instance $script:Configuration.Instance 'Runtime UUID was not captured.'
            Assert-Equal $captured.AppStartedAt (Get-IdleStartedAtToken $script:Configuration.AppStartedAt) 'App start identity was not captured.'
            Assert-Equal $captured.DockerContext 'desktop-linux' 'Docker context must remain pinned.'
            if (-not $script:SpawnFailure) { [IO.File]::WriteAllText(($path + '.ready'), '123') }
            $process = [pscustomobject]@{ HasExited = $script:SpawnFailure }
            $process | Add-Member -MemberType ScriptMethod -Name Refresh -Value {}
            return $process
        }
        try {
            Start-IdleWatchdog -Root $script:CaseRoot -DockerExecutable 'mock' -ComposeArguments @('-f', 'compose.yaml') -IdleMinutes 30
            $script:SpawnFailure = $true
            Assert-Throws { Start-IdleWatchdog -Root $script:CaseRoot -DockerExecutable 'mock' -ComposeArguments @() -IdleMinutes 30 } 'exited during startup'
        } finally { $env:WINDIR = $oldWindir; $env:DOCKER_CONTEXT = $oldContext; $env:DOCKER_HOST = $oldHost }
    }
    Run-Test 'Runtime activation retries unavailable services and accepts only a UUID' {
        . $Library
        $script:ActivationCode = 1; $script:ActivationOutput = ''
        function Invoke-IdleNative([string]$DockerExecutable, [string[]]$Arguments) {
            if ($Arguments[0] -eq 'compose') { return [pscustomobject]@{ ExitCode = 0; Output = ('a' * 64) } }
            Assert-Equal $Arguments[-1] 'activate' 'START must activate the runtime rather than passively probing.'
            return [pscustomobject]@{ ExitCode = $script:ActivationCode; Output = $script:ActivationOutput }
        }
        Assert-True (-not (Try-ActivateIdleRuntime -DockerExecutable 'mock' -ComposeArguments @())) 'Unavailable endpoint should be retried.'
        $script:ActivationCode = 0; $script:ActivationOutput = 'not-a-uuid'
        Assert-True (-not (Try-ActivateIdleRuntime -DockerExecutable 'mock' -ComposeArguments @())) 'Malformed activation must not be accepted.'
        $script:ActivationOutput = 'd' * 32
        Assert-True (Try-ActivateIdleRuntime -DockerExecutable 'mock' -ComposeArguments @()) 'Valid activation UUID should succeed.'
    }
    Run-Test 'Docker start timestamp retains nanoseconds across JSON round trips' {
        . $Library
        $rawStamp = '2026-12-04T10:00:00.123456789Z'
        $snapshot = New-Snapshot $script:Configuration.AppId $rawStamp 'app'
        $script:InspectionOutput = ConvertTo-Json -InputObject @($snapshot) -Depth 8
        function Invoke-IdleDocker { return [pscustomobject]@{ ExitCode = 0; Output = $script:InspectionOutput } }
        $actual = Get-IdleContainerSnapshot $script:Configuration $script:Configuration.AppId
        Assert-Equal $actual.State.StartedAt ('docker-started:' + $rawStamp) 'Docker nanoseconds were lost during JSON parsing.'
        $roundtrip = $actual.State | ConvertTo-Json | ConvertFrom-Json
        Assert-Equal $roundtrip.StartedAt $actual.State.StartedAt 'Stored monitor configuration converted the timestamp back to a DateTime.'
    }
    Run-Test 'Lifecycle mutex excludes a second process and releases cleanly' {
        . $Library
        $child = Join-Path $script:CaseRoot 'mutex-test.ps1'
        [IO.File]::WriteAllText($child, @'
param([string]$Library, [string]$Root)
. $Library
$lock = Enter-IdleLifecycleLock -Root $Root -WaitMilliseconds 0
if ($null -eq $lock) { exit 7 }
Exit-IdleLifecycleLock -Lock $lock
exit 0
'@)
        $hostExecutable = (Get-Process -Id $PID).Path
        $lock = Enter-IdleLifecycleLock -Root $script:CaseRoot -WaitMilliseconds 0
        Assert-True ($null -ne $lock) 'First process could not obtain the lifecycle mutex.'
        try {
            & $hostExecutable -NoLogo -NoProfile -ExecutionPolicy Bypass -File $child -Library $Library -Root $script:CaseRoot
            Assert-Equal $LASTEXITCODE 7 'Second process entered a held lifecycle mutex.'
        } finally { Exit-IdleLifecycleLock -Lock $lock }
        & $hostExecutable -NoLogo -NoProfile -ExecutionPolicy Bypass -File $child -Library $Library -Root $script:CaseRoot
        Assert-Equal $LASTEXITCODE 0 'Mutex was not released for the next lifecycle operation.'
    }
} finally { Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force }

Write-Host "`nIdle monitor tests: $script:Passed passed, $script:Failed failed."
if ($script:Failed -ne 0) { exit 1 }
exit 0
