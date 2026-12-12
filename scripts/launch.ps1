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
. (Join-Path $PSScriptRoot 'windows-preflight.ps1')
. (Join-Path $PSScriptRoot 'windows-shortcut.ps1')
$lifecycleLock = $null
$script:RequirementsReport = $null
$script:CurrentBuildLog = $null
$script:FailedDockerOutput = ''
$failurePhase = 'configuration'

function Say([string]$Message) { Write-Host "`n[ALGENT] $Message" -ForegroundColor Cyan }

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
        $failure = New-Object InvalidOperationException("Docker 명령 실패 (종료 $nativeExit): $($args -join ' ')")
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
    Say "전체 빌드 로그: $buildLog"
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
        if ($null -eq $buildExit) { throw 'Docker의 실행 결과 코드를 확인하지 못했습니다.' }
    } catch {
        throw "Docker 빌드 기록 실패. 로그: $buildLog. $($_.Exception.Message)"
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($buildExit -ne 0) {
        Write-Host "`n[ERROR] Docker 빌드 실패 (종료 $buildExit). 전체 빌드 로그: $buildLog" -ForegroundColor Red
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
        if ($Action -ne 'start') { throw 'Docker가 없습니다. START.bat를 실행하세요.' }
        Say 'Docker Desktop은 정부기관·기관 공동 사용 등 용도에 따라 유료 구독이 필요할 수 있습니다. https://docs.docker.com/subscription-billing/desktop-license/'
        $choice = Read-Host '조직의 이용 조건을 확인하고 Docker Desktop 설치를 계속할까요? [y/N]'
        if ($choice -ine 'y') { throw 'Docker Desktop 설치를 취소했습니다.' }
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if (-not $winget) {
            Start-Process 'https://docs.docker.com/desktop/setup/install/windows-install/'
            throw '공식 페이지에서 Docker Desktop을 설치하고 WSL 2 설정 후 START.bat를 다시 실행하세요.'
        }
        Say 'Docker Desktop을 설치합니다. 관리자 권한과 WSL 2 설정 안내를 확인하세요. 재부팅이 필요할 수 있습니다.'
        & $winget.Source install --exact --id Docker.DockerDesktop --source winget --accept-package-agreements --accept-source-agreements
        $installExit = $LASTEXITCODE
        if ($installExit -eq 3010 -or $installExit -eq 1641) {
            throw 'Windows 재시작이 필요합니다. 재시작 후 Docker Desktop을 열고 START.bat를 다시 실행하세요.'
        }
        if ($installExit -ne 0) { throw "Docker Desktop 설치 실패 (종료 $installExit). 설치기의 오류 내용을 확인하세요." }
        if (-not (Find-Docker)) { throw 'docker.exe를 찾지 못했습니다. 설치를 마친 후 START.bat를 다시 실행하세요.' }
    }
    if (-not (Test-Docker)) {
        if ($Action -ne 'start') { throw 'Docker Desktop을 실행한 뒤 다시 시도하세요.' }
        $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
        if (-not (Test-Path $desktop)) { throw 'Docker에 연결할 수 없습니다. Docker Desktop/Engine을 먼저 실행하세요.' }
        Say 'Docker Desktop을 시작합니다. 처음 실행 설정을 완료하세요.'
        Start-Process -FilePath $desktop
        $deadline = (Get-Date).AddSeconds(240)
        while (-not (Test-Docker)) {
            if ((Get-Date) -ge $deadline) { throw 'Docker Desktop이 240초 안에 준비되지 않았습니다. WSL 2 설정 또는 Windows 재시작 후 START.bat를 실행하세요.' }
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
        Say '기본 설정으로 .env를 만들었습니다. 다음 실행부터 기존 설정을 사용합니다.'
    }
    $accelerator = Read-Setting 'ACCELERATOR' 'cpu'
    $requestedAccelerator = $accelerator
    $env:NVIDIA_DEVICE_ID = Read-Setting 'NVIDIA_DEVICE_ID' '0'
    $portText = Read-Setting 'APP_PORT' '8100'
    $timeoutText = Read-Setting 'STARTUP_TIMEOUT' '900'
    $idleText = Read-Setting 'IDLE_SHUTDOWN_MINUTES' '30'
    if ($accelerator -cnotin @('auto', 'cpu', 'nvidia')) { throw '.env의 ACCELERATOR는 auto, cpu, nvidia 중 하나여야 합니다.' }
    if ($portText -notmatch '^\d{1,5}$' -or [int]$portText -lt 1 -or [int]$portText -gt 65535) { throw 'APP_PORT에는 1~65535의 정수를 입력하세요.' }
    if ($timeoutText -notmatch '^\d{1,5}$' -or [int]$timeoutText -lt 1 -or [int]$timeoutText -gt 86400) { throw 'STARTUP_TIMEOUT에는 1~86400초를 입력하세요.' }
    if ($idleText -notmatch '^\d{1,5}$' -or [int]$idleText -lt 0 -or [int]$idleText -gt 10080) { throw 'IDLE_SHUTDOWN_MINUTES에는 0~10080분을 입력하세요. 0이면 자동 종료를 끕니다.' }
    $env:APP_PORT = [string][int]$portText
    $env:ACCELERATOR = $accelerator
    $env:STARTUP_TIMEOUT = [string][int]$timeoutText
    $env:IDLE_SHUTDOWN_MINUTES = [string][int]$idleText
    $script:AppUrl = "http://127.0.0.1:$([int]$portText)"
    if ($Action -eq 'start') {
        Confirm-EngineSettings
        $version = (Get-Content -Raw -LiteralPath (Join-Path $Root 'VERSION')).Trim()
        Say "ALGENT $version · 이용·복구·업데이트·제거 안내: $Root/docs/사용자_매뉴얼.md"
        Say 'Docker Desktop 이용 조건: https://docs.docker.com/subscription-billing/desktop-license/'
        $windowsCaMode = Read-Setting 'WINDOWS_CA_MODE' 'auto'
        if ($windowsCaMode -cnotin @('auto', 'manual')) { throw 'WINDOWS_CA_MODE에는 auto 또는 manual을 입력하세요.' }
        $desktopShortcut = Read-Setting 'DESKTOP_SHORTCUT' '1'
        if ($desktopShortcut -cnotin @('0', '1')) { throw 'DESKTOP_SHORTCUT에는 0 또는 1을 입력하세요.' }
        $script:RequirementsReport = Show-WindowsRequirements -Root $Root -Accelerator $accelerator -SelectedGpuId $env:NVIDIA_DEVICE_ID
        # Before WSL setup, so the user can start again from the Desktop after a restart.
        $null = Sync-DesktopShortcut -Root $Root -Setting $desktopShortcut
        $failurePhase = 'wsl'
        $wslExit = Ensure-WSL -Root $Root
        if ($wslExit -eq 3010) {
            Say 'WSL 설정에 재시작이 필요합니다. 작업 저장 후 Windows를 다시 켜고 START.bat 또는 ALGENT.exe를 실행하세요.'
            exit 3010
        }
    }
    $failurePhase = 'lifecycle'
    if ($Action -in @('start', 'stop')) {
        $lifecycleLock = Enter-IdleLifecycleLock -Root $Root -WaitMilliseconds 30000
        if ($null -eq $lifecycleLock) { throw '다른 시작·종료 작업이 진행 중입니다. 완료 후 다시 시도하세요.' }
    }
    $failurePhase = 'docker'
    Ensure-Docker
    if ($Action -eq 'start') {
        Add-DockerRequirements -Report $script:RequirementsReport -DockerExecutable $script:Docker
        $failurePhase = 'preflight'
        $accelerator = Initialize-Hardware $requestedAccelerator
        $failurePhase = 'certificates'
        $certificateDirectory = Join-Path $Root 'certificates/generated'
        $certificates = Export-WindowsTrustedCertificates -OutputDirectory $certificateDirectory -Mode $windowsCaMode
        $env:ALGAE_CA_BUNDLE_SHA256 = [string]$certificates.BundleSha256
        Say "Windows에서 확인한 루트 인증서 $($certificates.Count)개를 준비했습니다 ($windowsCaMode)."
    }
    Set-DeploymentCompose $accelerator

    switch ($Action) {
        'start' {
            $failurePhase = 'build'
            Say '화면과 에이전트 실행 환경을 빌드합니다. 첫 설치는 시간이 걸릴 수 있습니다.'
            $buildExit = Invoke-ComposeBuild
            if ($buildExit -ne 0) {
                try { Exit-IdleLifecycleLock -Lock $lifecycleLock } catch {}
                $lifecycleLock = $null
                try { Report-DeploymentFailure -Report $script:RequirementsReport -Phase $failurePhase -Message 'Docker build failed.' -ExitCode $buildExit -BuildLogPath $script:CurrentBuildLog -CurrentCommandOutput $script:FailedDockerOutput -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs } catch {}
                exit $buildExit
            }
            $failurePhase = 'assets'
            Say '컨테이너 자원을 확인하고 실행 자료를 준비합니다.'
            # One container: an advisory resource measurement, then asset preparation.
            Invoke-Compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-assets --measure-resources
            Say "Ollama를 시작합니다 ($accelerator)."
            $failurePhase = 'ollama'
            Start-DeploymentOllama $requestedAccelerator $accelerator
            Say '답변·문서 검색 모델을 준비합니다. 설치된 모델은 해시를 확인해 재사용합니다.'
            $failurePhase = 'models'
            Invoke-Compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-models
            Confirm-DeploymentAccelerator $requestedAccelerator
            Say '화면과 에이전트를 시작합니다.'
            $failurePhase = 'app'
            Invoke-Compose up -d app
            $deadline = (Get-Date).AddSeconds([int]$timeoutText)
            $idleActivated = $false
            $failurePhase = 'readiness'
            Say "에이전트 준비를 기다립니다: $script:AppUrl (최대 ${timeoutText}초)."
            while ($true) {
                if (-not $idleActivated) {
                    $idleActivated = Try-ActivateIdleRuntime -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs
                }
                if ($idleActivated -and (Test-Ready)) { break }
                if ((Get-Date) -ge $deadline) {
                    Invoke-Compose ps
                    Invoke-Compose logs --tail 60 app ollama
                    throw '에이전트 시작 제한 시간을 초과했습니다. launch.ps1 -Action logs로 오류를 확인한 뒤 다시 시작하세요.'
                }
                Start-Sleep -Seconds 1
            }
            $failurePhase = 'idle-monitor'
            Start-IdleWatchdog -Root $Root -DockerExecutable $script:Docker -ComposeArguments $script:ComposeArgs -IdleMinutes ([int]$idleText)
            Say "준비 완료: $script:AppUrl | 종료: STOP.bat"
            if ($env:ALGAE_NO_BROWSER -ne '1') { Start-Process $script:AppUrl }
        }
        'stop' {
            Invoke-Compose down
            Say '종료했습니다. 모델·자료·설정은 보존됩니다.'
        }
        'status' {
            Invoke-Compose ps --all
            if (-not (Test-Ready)) { throw '에이전트에 연결할 수 없습니다. 시작 파일과 로그를 확인하세요.' }
            Say "에이전트 준비 완료: $script:AppUrl"
        }
        'logs' { Invoke-Compose logs --tail 150 --follow app ollama }
        'doctor' {
            Invoke-Docker version
            Say "설정 확인 완료. 가속 모드=$accelerator, 접속 주소=$script:AppUrl"
            Invoke-Compose ps --all
            if (-not (Test-Ready)) { throw '에이전트에 연결할 수 없습니다. 시작 파일과 로그를 확인하세요.' }
            Say '준비 상태를 확인했습니다.'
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
