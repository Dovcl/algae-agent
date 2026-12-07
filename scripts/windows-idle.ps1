# Windows PowerShell 5.1 compatible host-side idle monitor. Docker is accessed
# only through its CLI; no Docker socket is exposed to either container.
function Get-IdleMutexName([string]$Root) {
    $normalized = [IO.Path]::GetFullPath($Root).TrimEnd([char[]]'\/').ToUpperInvariant()
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($normalized)))).Replace('-', '') }
    finally { $sha.Dispose() }
    return ('AlgaeAgentLifecycle-' + $hash)
}

function Enter-IdleLifecycleLock([string]$Root, [int]$WaitMilliseconds = 30000) {
    $mutex = New-Object Threading.Mutex($false, (Get-IdleMutexName -Root $Root))
    try {
        try { $acquired = $mutex.WaitOne($WaitMilliseconds) }
        catch [Threading.AbandonedMutexException] { $acquired = $true }
        if ($acquired) { return $mutex }
        $mutex.Dispose()
        return $null
    } catch { $mutex.Dispose(); throw }
}

function Exit-IdleLifecycleLock($Lock) {
    if ($null -ne $Lock) {
        try { $Lock.ReleaseMutex() } finally { $Lock.Dispose() }
    }
}

function Invoke-IdleNative([string]$DockerExecutable, [string[]]$Arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $global:LASTEXITCODE = $null
        $lines = @(& $DockerExecutable @Arguments 2>&1 | ForEach-Object { $_.ToString() })
        $code = $global:LASTEXITCODE
        if ($null -eq $code) { $code = -1 }
        return [pscustomobject]@{ ExitCode = [int]$code; Output = ($lines -join "`n").Trim() }
    } finally { $ErrorActionPreference = $previous }
}

function Invoke-IdleDocker($Configuration, [string[]]$Arguments) {
    $allArguments = @()
    if ($Configuration.DockerContext) { $allArguments += @('--context', [string]$Configuration.DockerContext) }
    $allArguments += $Arguments
    return Invoke-IdleNative -DockerExecutable $Configuration.DockerExecutable -Arguments $allArguments
}

function Get-IdleContainerSnapshot($Configuration, [string]$Id) {
    $result = Invoke-IdleDocker -Configuration $Configuration -Arguments @('inspect', $Id)
    if ($result.ExitCode -ne 0) {
        if ($result.Output -match '(?i)no such (object|container)') { return $null }
        throw "Docker inspection failed (exit $($result.ExitCode)): $($result.Output)"
    }
    $items = @($result.Output | ConvertFrom-Json)
    if ($items.Count -ne 1 -or $items[0].Id -cne $Id) { throw 'Docker returned an unexpected container identity.' }
    # ConvertFrom-Json turns ISO timestamps into DateTime on some PowerShell
    # versions. Preserve Docker's full nanosecond string before it is truncated.
    $stamp = [regex]::Match($result.Output, '"StartedAt"\s*:\s*"([^"]+)"')
    if (-not $stamp.Success) { throw 'Docker did not return a container start timestamp.' }
    $items[0].State.StartedAt = 'docker-started:' + $stamp.Groups[1].Value
    return $items[0]
}

function Get-IdleStartedAtToken($StartedAt) {
    $value = [string]$StartedAt
    if ($value.StartsWith('docker-started:')) { return $value }
    return ('docker-started:' + $value)
}

function Test-IdleContainerIdentity($Snapshot, [string]$Id, [string]$StartedAt, [string]$Project, [string]$Service) {
    return ($null -ne $Snapshot -and $Snapshot.Id -ceq $Id -and
        (Get-IdleStartedAtToken $Snapshot.State.StartedAt) -ceq (Get-IdleStartedAtToken $StartedAt) -and
        $Snapshot.Config.Labels.'com.docker.compose.project' -ceq $Project -and
        $Snapshot.Config.Labels.'com.docker.compose.service' -ceq $Service)
}

function Invoke-IdleWatchCycle($Configuration) {
    $lock = Enter-IdleLifecycleLock -Root $Configuration.Root -WaitMilliseconds 0
    if ($null -eq $lock) { return 'wait' }
    try {
        $app = Get-IdleContainerSnapshot -Configuration $Configuration -Id $Configuration.AppId
        $ollama = Get-IdleContainerSnapshot -Configuration $Configuration -Id $Configuration.OllamaId
        if (-not (Test-IdleContainerIdentity $app $Configuration.AppId $Configuration.AppStartedAt $Configuration.Project 'app') -or
            -not (Test-IdleContainerIdentity $ollama $Configuration.OllamaId $Configuration.OllamaStartedAt $Configuration.Project 'ollama')) {
            return 'stale'
        }
        if (-not $app.State.Running -and -not $Configuration.StopIssued) { return 'stale' }
        if ($app.State.Restarting -or $ollama.State.Restarting) { return 'wait' }
        if (-not $Configuration.Claimed) {
            $probe = Invoke-IdleDocker -Configuration $Configuration -Arguments @(
                'exec', $Configuration.AppId, 'python', '/opt/deploy/idle.py', 'probe', '--instance', $Configuration.Instance)
            switch ($probe.ExitCode) {
                0 { return 'wait' }
                10 { $Configuration.Claimed = $true }
                20 { return 'stale' }
                21 { return 'disabled' }
                default { throw "Idle probe failed (exit $($probe.ExitCode)): $($probe.Output)" }
            }
        }
        # A concurrent START/STOP uses the same mutex. Repeat identity checks
        # after the claim as protection against changes made outside the launcher.
        $app = Get-IdleContainerSnapshot -Configuration $Configuration -Id $Configuration.AppId
        $ollama = Get-IdleContainerSnapshot -Configuration $Configuration -Id $Configuration.OllamaId
        if (-not (Test-IdleContainerIdentity $app $Configuration.AppId $Configuration.AppStartedAt $Configuration.Project 'app') -or
            -not (Test-IdleContainerIdentity $ollama $Configuration.OllamaId $Configuration.OllamaStartedAt $Configuration.Project 'ollama')) {
            return 'stale'
        }
        # If a previous stop partially succeeded, the frozen app can already be
        # stopped. Retry the captured IDs only; a new StartedAt cancels this path.
        if (-not ($Configuration.StopIssued -and $Configuration.Confirmed -and -not $app.State.Running)) {
            if (-not $app.State.Running) { return 'stale' }
            $confirm = Invoke-IdleDocker -Configuration $Configuration -Arguments @(
                'exec', $Configuration.AppId, 'python', '/opt/deploy/idle.py', 'confirm', '--instance', $Configuration.Instance)
            if ($confirm.ExitCode -eq 20 -or $confirm.ExitCode -eq 21) { return 'stale' }
            if ($confirm.ExitCode -ne 10) { throw "Idle confirmation failed (exit $($confirm.ExitCode)): $($confirm.Output)" }
            $Configuration.Confirmed = $true
        }
        $Configuration.StopIssued = $true
        $stop = Invoke-IdleDocker -Configuration $Configuration -Arguments @(
            'stop', '--time', '30', $Configuration.AppId, $Configuration.OllamaId)
        if ($stop.ExitCode -ne 0) { throw "Idle stop failed (exit $($stop.ExitCode)): $($stop.Output)" }
        Write-Host ('[{0}] Idle timeout reached; stopped the app and Ollama containers.' -f (Get-Date -Format o))
        return 'stopped'
    } catch {
        Write-Host ('[{0}] {1}; will retry without stopping unverified containers.' -f (Get-Date -Format o), $_.Exception.Message)
        return 'error'
    } finally { Exit-IdleLifecycleLock -Lock $lock }
}

function Try-ActivateIdleRuntime([string]$DockerExecutable, [string[]]$ComposeArguments) {
    $ids = Invoke-IdleNative -DockerExecutable $DockerExecutable -Arguments (@('compose') + $ComposeArguments + @('ps', '-q', 'app'))
    $valid = @($ids.Output -split '\r?\n' | Where-Object { $_ -cmatch '^[a-f0-9]{64}$' })
    if ($ids.ExitCode -ne 0 -or $valid.Count -ne 1) { return $false }
    $activated = Invoke-IdleNative -DockerExecutable $DockerExecutable -Arguments @(
        'exec', $valid[0], 'python', '/opt/deploy/idle.py', 'activate')
    return ($activated.ExitCode -eq 0 -and $activated.Output -cmatch '^[a-f0-9]{32}$')
}

function Start-IdleWatchdog([string]$Root, [string]$DockerExecutable, [string[]]$ComposeArguments, [int]$IdleMinutes) {
    if ($IdleMinutes -eq 0) { return }
    $configuration = [pscustomobject]@{
        Root = [IO.Path]::GetFullPath($Root); DockerExecutable = $DockerExecutable; DockerContext = ''
        AppId = ''; OllamaId = ''; AppStartedAt = ''; OllamaStartedAt = ''; Project = ''; Instance = ''
        Claimed = $false; Confirmed = $false; StopIssued = $false; PollSeconds = 15
    }
    # DOCKER_HOST is already inherited by the child. An explicit context would
    # override it, so pin the current named context only when no host is supplied.
    if ($env:DOCKER_CONTEXT) {
        $configuration.DockerContext = $env:DOCKER_CONTEXT
    } elseif (-not $env:DOCKER_HOST) {
        $context = Invoke-IdleNative -DockerExecutable $DockerExecutable -Arguments @('context', 'show')
        if ($context.ExitCode -ne 0 -or -not $context.Output) { throw 'Cannot determine the Docker context for automatic shutdown.' }
        $configuration.DockerContext = $context.Output
    }
    foreach ($service in @('app', 'ollama')) {
        $ids = Invoke-IdleDocker -Configuration $configuration -Arguments (@('compose') + $ComposeArguments + @('ps', '-q', $service))
        $valid = @($ids.Output -split '\r?\n' | Where-Object { $_ -cmatch '^[a-f0-9]{64}$' })
        if ($ids.ExitCode -ne 0 -or $valid.Count -ne 1) { throw "Cannot identify exactly one $service container for automatic shutdown." }
        if ($service -eq 'app') { $configuration.AppId = $valid[0] } else { $configuration.OllamaId = $valid[0] }
    }
    $app = Get-IdleContainerSnapshot -Configuration $configuration -Id $configuration.AppId
    $ollama = Get-IdleContainerSnapshot -Configuration $configuration -Id $configuration.OllamaId
    if ($null -eq $app -or $null -eq $ollama -or -not $app.State.Running -or -not $ollama.State.Running) {
        throw 'Both deployment containers must be running before automatic shutdown can be armed.'
    }
    $configuration.Project = [string]$app.Config.Labels.'com.docker.compose.project'
    $configuration.AppStartedAt = Get-IdleStartedAtToken $app.State.StartedAt
    $configuration.OllamaStartedAt = Get-IdleStartedAtToken $ollama.State.StartedAt
    if (-not $configuration.Project -or
        -not (Test-IdleContainerIdentity $app $configuration.AppId $configuration.AppStartedAt $configuration.Project 'app') -or
        -not (Test-IdleContainerIdentity $ollama $configuration.OllamaId $configuration.OllamaStartedAt $configuration.Project 'ollama')) {
        throw 'Deployment container labels do not match; automatic shutdown was not armed.'
    }
    $instance = Invoke-IdleDocker -Configuration $configuration -Arguments @('exec', $configuration.AppId, 'python', '/opt/deploy/idle.py', 'instance')
    if ($instance.ExitCode -ne 0 -or $instance.Output -cnotmatch '^[a-f0-9]{32}$') { throw 'The running app did not return a valid idle-monitor instance identifier.' }
    $configuration.Instance = $instance.Output
    $directory = Join-Path $Root '.runtime'
    [void](New-Item -ItemType Directory -Path $directory -Force)
    $prefix = Join-Path $directory ('idle-watch-' + [guid]::NewGuid().ToString('N'))
    $configurationPath = $prefix + '.json'
    $configuration | ConvertTo-Json | Set-Content -LiteralPath $configurationPath -Encoding UTF8
    $system = Join-Path $env:WINDIR 'System32'
    if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) { $system = Join-Path $env:WINDIR 'Sysnative' }
    $powershell = Join-Path $system 'WindowsPowerShell/v1.0/powershell.exe'
    $scriptPath = Join-Path $Root 'scripts/idle-watch.ps1'
    if (-not (Test-Path -LiteralPath $scriptPath)) { throw 'The idle-watch.ps1 launcher helper is missing.' }
    $process = Start-Process -FilePath $powershell -ArgumentList ('-NoLogo -NoProfile -ExecutionPolicy Bypass -File "{0}" -ConfigurationPath "{1}"' -f $scriptPath, $configurationPath) `
        -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput ($prefix + '.log') -RedirectStandardError ($prefix + '.err.log') -PassThru
    $deadline = (Get-Date).AddSeconds(5)
    while (-not (Test-Path -LiteralPath ($configurationPath + '.ready'))) {
        $process.Refresh()
        if ($process.HasExited) { throw "Automatic shutdown monitor exited during startup. See $prefix.err.log" }
        if ((Get-Date) -ge $deadline) { throw "Automatic shutdown monitor did not start. See $prefix.err.log" }
        Start-Sleep -Milliseconds 100
    }
    Write-Host "[Algae Agent] Automatic shutdown after $IdleMinutes idle minutes is armed. Monitor log: $prefix.log"
}
