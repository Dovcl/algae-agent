param(
    [ValidateSet('start', 'stop', 'status', 'logs', 'doctor')]
    [string]$Action = 'start'
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$script:Docker = $null
$script:ComposeArgs = @()
. (Join-Path $PSScriptRoot 'windows-wsl.ps1')
. (Join-Path $PSScriptRoot 'windows-certificates.ps1')
. (Join-Path $PSScriptRoot 'windows-idle.ps1')
. (Join-Path $PSScriptRoot 'windows-requirements.ps1')
. (Join-Path $PSScriptRoot 'windows-shortcut.ps1')
$lifecycleLock = $null
$script:RequirementsReport = $null
$script:CurrentBuildLog = $null
$script:FailedDockerOutput = ''
$failurePhase = 'configuration'

function Say([string]$Message) { Write-Host "`n[Algae Agent] $Message" -ForegroundColor Cyan }

function Invoke-Docker {
    $script:FailedDockerOutput = ''
    # stdout and stderr are read concurrently, so a final error line can be
    # merged ahead of buffered stdout. Separate bounded tails keep that error
    # from being evicted by the output that follows it (150 + 50 lines).
    $tail = New-Object 'Collections.Generic.Queue[string]'
    $errorTail = New-Object 'Collections.Generic.Queue[string]'
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $global:LASTEXITCODE = $null
        & $script:Docker @args 2>&1 | ForEach-Object {
            $line = $_.ToString()
            if ($_ -is [Management.Automation.ErrorRecord]) {
                if ($errorTail.Count -ge 50) { [void]$errorTail.Dequeue() }
                $errorTail.Enqueue($line)
            } else {
                if ($tail.Count -ge 150) { [void]$tail.Dequeue() }
                $tail.Enqueue($line)
            }
            Write-Host $line
        }
        $nativeExit = $global:LASTEXITCODE
        if ($null -eq $nativeExit) { $nativeExit = 1 }
    } finally { $ErrorActionPreference = $previous }
    if ($nativeExit -ne 0) {
        $script:FailedDockerOutput = ($tail.ToArray() + $errorTail.ToArray()) -join "`n"
        $failure = New-Object InvalidOperationException("docker command failed (exit $nativeExit): $($args -join ' ')")
        $failure.Data['NativeExitCode'] = [int]$nativeExit
        throw $failure
    }
}

function Invoke-Compose {
    Invoke-Docker compose @script:ComposeArgs @args
}

function Invoke-ComposeBuild {
    $directory = Join-Path $Root '.runtime'
    [void](New-Item -ItemType Directory -Path $directory -Force)
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $buildLog = Join-Path $directory ("build-$stamp.log")
    $suffix = 1
    while (Test-Path -LiteralPath $buildLog) {
        $buildLog = Join-Path $directory ("build-$stamp-$suffix.log")
        $suffix++
    }
    $script:CurrentBuildLog = $buildLog
    if ($null -ne $script:RequirementsReport) { $script:RequirementsReport.CurrentBuildLogPath = $buildLog }
    Say "Full build log: $buildLog"
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    # PowerShell 5.1 wraps redirected native stderr in ErrorRecord objects.
    # Treat Docker's progress as text and decide failure from the native exit
    # code. This local preference also keeps PowerShell 7 behavior consistent.
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $global:LASTEXITCODE = $null
        & $script:Docker compose @script:ComposeArgs --progress plain build app 2>&1 |
            ForEach-Object { $_.ToString() } |
            Tee-Object -FilePath $buildLog -ErrorAction Stop |
            ForEach-Object { Write-Host $_ }
        $buildExit = $global:LASTEXITCODE
        if ($null -eq $buildExit) { throw 'Docker did not return a native process exit code.' }
    } catch {
        throw "Docker build logging failed. Build log: $buildLog. $($_.Exception.Message)"
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($buildExit -ne 0) {
        Write-Host "`n[ERROR] Docker build failed (exit $buildExit). Full build log: $buildLog" -ForegroundColor Red
    }
    return [int]$buildExit
}

# Read plain scalar values only. The env file is never dot-sourced or evaluated.
function Read-Setting([string]$Key, [string]$Fallback) {
    $result = $Fallback
    foreach ($line in [IO.File]::ReadAllLines((Join-Path $Root '.env'), [Text.Encoding]::UTF8)) {
        if ($line -match ('^\s*' + [regex]::Escape($Key) + '\s*=\s*(.*)$')) {
            $result = ($Matches[1] -replace '\s+#.*$', '').Trim()
            if (($result.StartsWith('"') -and $result.EndsWith('"')) -or
                ($result.StartsWith("'") -and $result.EndsWith("'"))) {
                if ($result.Length -ge 2) { $result = $result.Substring(1, $result.Length - 2) }
            }
        }
    }
    return $result
}

function Find-Docker {
    $cmd = Get-Command docker.exe -ErrorAction SilentlyContinue
    if ($cmd) { $script:Docker = $cmd.Source; return $true }
    $standard = Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe'
    if (Test-Path $standard) { $script:Docker = $standard; return $true }
    return $false
}

function Test-Docker {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $script:Docker info *> $null
        return ($LASTEXITCODE -eq 0)
    } finally { $ErrorActionPreference = $previous }
}

function Ensure-Docker {
    if (-not (Find-Docker)) {
        if ($Action -ne 'start') { throw 'Docker is not installed. Run START.bat first.' }
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if (-not $winget) {
            Start-Process 'https://docs.docker.com/desktop/setup/install/windows-install/'
            throw 'Install Docker Desktop from the opened official page, complete WSL 2 setup, then run START.bat again.'
        }
        Say 'Installing Docker Desktop. Complete administrator/WSL 2 prompts; a reboot may be required.'
        & $winget.Source install --exact --id Docker.DockerDesktop --source winget --accept-package-agreements --accept-source-agreements
        $installExit = $LASTEXITCODE
        if ($installExit -eq 3010 -or $installExit -eq 1641) {
            throw 'Docker installation requires a Windows restart. Restart Windows, open Docker Desktop, then run START.bat again.'
        }
        if ($installExit -ne 0) { throw "Docker Desktop installation failed (exit $installExit). Check installer output." }
        if (-not (Find-Docker)) { throw 'Docker installation completed but docker.exe was not found. Reopen START.bat after installation.' }
    }
    if (-not (Test-Docker)) {
        if ($Action -ne 'start') { throw 'Docker Desktop is not running. Open Docker Desktop before using this command.' }
        $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
        if (-not (Test-Path $desktop)) { throw 'Docker daemon is unavailable. Start Docker Desktop/Engine first.' }
        Say 'Starting Docker Desktop. Finish its first-run setup if prompted.'
        Start-Process -FilePath $desktop
        $deadline = (Get-Date).AddSeconds(240)
        while (-not (Test-Docker)) {
            if ((Get-Date) -ge $deadline) { throw 'Docker Desktop did not become ready in 240 seconds. Complete WSL 2/setup or reboot Windows, then run START.bat again.' }
            Start-Sleep -Seconds 2
        }
    }
    Invoke-Docker compose version
}

function Test-Ready {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$script:AppUrl/api/deployment/ready" -TimeoutSec 5 -Proxy $null
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 300)
    } catch { return $false }
}

try {
    Set-Location -LiteralPath $Root
    $envFile = Join-Path $Root '.env'
    if (-not (Test-Path $envFile)) {
        Copy-Item -LiteralPath (Join-Path $Root '.env.example') -Destination $envFile
        Say 'Created .env from .env.example. Existing settings are preserved on subsequent starts.'
    }
    $accelerator = Read-Setting 'ACCELERATOR' 'cpu'
    $portText = Read-Setting 'APP_PORT' '8100'
    $timeoutText = Read-Setting 'STARTUP_TIMEOUT' '900'
    $idleText = Read-Setting 'IDLE_SHUTDOWN_MINUTES' '30'
    if ($accelerator -cnotin @('cpu', 'nvidia')) { throw 'ACCELERATOR in .env must be cpu or nvidia.' }
    if ($portText -notmatch '^\d{1,5}$' -or [int]$portText -lt 1 -or [int]$portText -gt 65535) { throw 'APP_PORT must be 1..65535.' }
    if ($timeoutText -notmatch '^\d{1,5}$' -or [int]$timeoutText -lt 1 -or [int]$timeoutText -gt 86400) { throw 'STARTUP_TIMEOUT must be 1..86400 seconds.' }
    if ($idleText -notmatch '^\d{1,5}$' -or [int]$idleText -lt 0 -or [int]$idleText -gt 10080) { throw 'IDLE_SHUTDOWN_MINUTES must be 0..10080 minutes (0 disables automatic shutdown).' }
    $env:APP_PORT = [string][int]$portText
    $env:ACCELERATOR = $accelerator
    $env:STARTUP_TIMEOUT = [string][int]$timeoutText
    $env:IDLE_SHUTDOWN_MINUTES = [string][int]$idleText
    $script:AppUrl = "http://127.0.0.1:$([int]$portText)"
    if ($Action -eq 'start') {
        $windowsCaMode = Read-Setting 'WINDOWS_CA_MODE' 'auto'
        if ($windowsCaMode -cnotin @('auto', 'manual')) { throw 'WINDOWS_CA_MODE in .env must be auto or manual.' }
        $desktopShortcut = Read-Setting 'DESKTOP_SHORTCUT' '1'
        if ($desktopShortcut -cnotin @('0', '1')) { throw 'DESKTOP_SHORTCUT in .env must be 0 or 1.' }
        $script:RequirementsReport = Show-WindowsRequirements -Root $Root -Accelerator $accelerator -SelectedGpuId (Read-Setting 'NVIDIA_DEVICE_ID' '0')
        # Before WSL setup, so the user can start again from the Desktop after a restart.
        $null = Sync-DesktopShortcut -Root $Root -Setting $desktopShortcut
        $failurePhase = 'wsl'
        $wslExit = Ensure-WSL -Root $Root
        if ($wslExit -eq 3010) {
            Say 'WSL setup requires a restart. Save your work, restart Windows, then run START.bat or START.exe again. Setup will continue after the WSL check.'
            exit 3010
        }
    }
    $failurePhase = 'lifecycle'
    if ($Action -in @('start', 'stop')) {
        $lifecycleLock = Enter-IdleLifecycleLock -Root $Root -WaitMilliseconds 30000
        if ($null -eq $lifecycleLock) { throw 'Another start, stop, or automatic shutdown is in progress. Run this command again after it finishes.' }
    }
    $failurePhase = 'docker'
    Ensure-Docker
    if ($Action -eq 'start') {
        Add-DockerRequirements -Report $script:RequirementsReport -DockerExecutable $script:Docker
        $failurePhase = 'certificates'
        $certificateDirectory = Join-Path $Root 'certificates/generated'
        $certificates = Export-WindowsTrustedCertificates -OutputDirectory $certificateDirectory -Mode $windowsCaMode
        $env:ALGAE_CA_BUNDLE_SHA256 = [string]$certificates.BundleSha256
        Say "Prepared $($certificates.Count) Windows-validated root certificate(s) for the deployment ($windowsCaMode mode)."
    }
    $script:ComposeArgs = @('--project-directory', $Root, '--env-file', $envFile, '-f', (Join-Path $Root 'compose.yaml'))
    if ($accelerator -eq 'nvidia') { $script:ComposeArgs += @('-f', (Join-Path $Root 'compose.gpu.yaml')) }
    Invoke-Compose config --quiet

    switch ($Action) {
        'start' {
            $failurePhase = 'build'
            Say 'Building the isolated UI and agent environment. First installation can take a long time.'
            $buildExit = Invoke-ComposeBuild
            if ($buildExit -ne 0) {
                try { Exit-IdleLifecycleLock -Lock $lifecycleLock } catch {}
                $lifecycleLock = $null
                try { Report-DeploymentFailure -Report $script:RequirementsReport -Phase $failurePhase -Message 'Docker build failed.' -ExitCode $buildExit -BuildLogPath $script:CurrentBuildLog -CurrentCommandOutput $script:FailedDockerOutput -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs } catch {}
                exit $buildExit
            }
            $failurePhase = 'assets'
            Say 'Measuring container resources and preparing private runtime resources.'
            # One container: an advisory resource measurement, then asset preparation.
            Invoke-Compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-assets --measure-resources
            Say "Starting Ollama ($accelerator)."
            $failurePhase = 'ollama'
            Invoke-Compose up -d ollama
            Say 'Preparing language and embedding models. First start downloads model files.'
            $failurePhase = 'models'
            Invoke-Compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-models
            Say 'Starting the UI and agent.'
            $failurePhase = 'app'
            Invoke-Compose up -d app
            $deadline = (Get-Date).AddSeconds([int]$timeoutText)
            $idleActivated = $false
            $failurePhase = 'readiness'
            Say "Waiting for agent readiness: $script:AppUrl (maximum ${timeoutText}s)."
            while ($true) {
                if (-not $idleActivated) {
                    $idleActivated = Try-ActivateIdleRuntime -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs
                }
                if ($idleActivated -and (Test-Ready)) { break }
                if ((Get-Date) -ge $deadline) {
                    Invoke-Compose ps
                    Invoke-Compose logs --tail 60 app ollama
                    throw 'Agent readiness timed out. Run launch.ps1 -Action logs, resolve the reported problem, then start again.'
                }
                Start-Sleep -Seconds 1
            }
            $failurePhase = 'idle-monitor'
            Start-IdleWatchdog -Root $Root -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs -IdleMinutes ([int]$idleText)
            Say "Ready: $script:AppUrl | Stop: STOP.bat"
            if ($env:ALGAE_NO_BROWSER -ne '1') { Start-Process $script:AppUrl }
        }
        'stop' {
            Invoke-Compose down
            Say 'Stopped this deployment. Downloaded models, resources, and configuration are preserved.'
        }
        'status' {
            Invoke-Compose ps --all
            if (-not (Test-Ready)) { throw 'Agent readiness endpoint is unavailable.' }
            Say "Agent ready: $script:AppUrl"
        }
        'logs' { Invoke-Compose logs --tail 150 --follow app ollama }
        'doctor' {
            Invoke-Docker version
            Say "Configuration valid. Accelerator=$accelerator; browser address=$script:AppUrl"
            Invoke-Compose ps --all
            if (-not (Test-Ready)) { throw 'Readiness endpoint is unavailable; start the deployment or inspect logs.' }
            Say 'Readiness check passed.'
        }
    }
    exit 0
} catch {
    $failureMessage = $_.Exception.Message
    $failureCode = 1
    if ($_.Exception.Data.Contains('NativeExitCode')) { $failureCode = [int]$_.Exception.Data['NativeExitCode'] }
    $failedCommandOutput = $script:FailedDockerOutput
    Write-Host "`n[ERROR] $failureMessage" -ForegroundColor Red
    try { Exit-IdleLifecycleLock -Lock $lifecycleLock } catch {}
    $lifecycleLock = $null
    if ($Action -eq 'start') {
        try { Report-DeploymentFailure -Report $script:RequirementsReport -Phase $failurePhase -Message $failureMessage -ExitCode $failureCode -BuildLogPath $script:CurrentBuildLog -CurrentCommandOutput $failedCommandOutput -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs } catch {}
    }
    exit $failureCode
} finally {
    Exit-IdleLifecycleLock -Lock $lifecycleLock
}
