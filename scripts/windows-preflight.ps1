# Host-side preflight before the app build, Ollama image, or model downloads.
function Get-PreflightLimit([string]$Key, [string]$Default) {
    $value = Read-Setting $Key $Default
    if ($value -notmatch '^[0-9]{1,4}$' -or [int]$value -lt 1) { throw "$Key 값은 양의 정수여야 합니다." }
    return [int]$value
}

function Confirm-EngineSettings {
    $defaults = [ordered]@{ ALGENT_NUM_CTX = '32768'; ALGENT_QUERY_TIMEOUT_SECONDS = '420'; ALGENT_LLM_CALL_TIMEOUT_SECONDS = '180'; ALGENT_CPU_THREADS = 'auto'; ALGENT_WARMUP = 'auto' }
    foreach ($key in $defaults.Keys) {
        $value = Read-Setting $key $defaults[$key]
        switch ($key) {
            'ALGENT_NUM_CTX' { if ($value -cnotin @('16384', '32768')) { throw 'ALGENT_NUM_CTX에는 16384 또는 32768을 입력하세요.' } }
            'ALGENT_WARMUP' { if ($value -cnotin @('auto', '1', '0')) { throw 'ALGENT_WARMUP에는 auto, 0, 1 중 하나를 입력하세요.' } }
            default {
                $maximum = 7200
                if ($key -eq 'ALGENT_CPU_THREADS') { $maximum = 1024 }
                if (-not ($key -eq 'ALGENT_CPU_THREADS' -and $value -ceq 'auto')) {
                    if ($value -notmatch '^[0-9]{1,4}$' -or [int]$value -lt 1 -or [int]$value -gt $maximum) { throw "$key 값은 1~$maximum 사이 정수여야 합니다." }
                }
            }
        }
        [Environment]::SetEnvironmentVariable($key, $value, 'Process')
    }
}

function Select-LocalCpuArchive {
    $manifest = Join-Path $Root 'config/cpu-image.sha256'
    if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { return }
    $lines = [IO.File]::ReadAllLines($manifest)
    if ($lines.Count -ne 2 -or $lines[0] -cnotmatch '^([a-f0-9]{64})  ALGENT-ollama-cpu-linux-amd64[.]tar[.]gz$') { throw 'CPU 이미지 배포 정보가 올바르지 않습니다.' }
    $script:CpuArchiveSha = $Matches[1]
    if ($lines[1] -cnotmatch '^([a-f0-9]{64})  (algent/ollama-cpu:0[.]40[.]7-amd64)$') { throw 'CPU 이미지 등록 정보가 올바르지 않습니다.' }
    $script:CpuImageId = 'sha256:' + $Matches[1]
    $script:CpuImageTag = $Matches[2]
    $file = Join-Path $Root 'ALGENT-ollama-cpu-linux-amd64.tar.gz'
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        $dist = Join-Path $Root 'dist/ALGENT-ollama-cpu-linux-amd64.tar.gz'
        if (Test-Path -LiteralPath $dist -PathType Leaf) { $file = $dist }
    }
    $cached = Invoke-RequirementsNative $script:Docker @('image', 'inspect', '--format', '{{.Id}}', $script:CpuImageTag)
    if (-not (Test-Path -LiteralPath $file -PathType Leaf) -and $cached.Output -cne $script:CpuImageId) { return }
    $platform = Invoke-RequirementsNative $script:Docker @('info', '--format', '{{.OSType}}/{{.Architecture}}')
    if ($platform.Output -cnotin @('linux/amd64', 'linux/x86_64')) { Say '로컬 경량 이미지는 Linux amd64 전용입니다. 현재 플랫폼의 기본 이미지를 사용합니다.'; return }
    if ($cached.ExitCode -eq 0 -and $cached.Output -cne $script:CpuImageId) { throw '같은 이름의 다른 CPU 이미지가 있습니다. 로컬 태그와 배포 버전을 확인하세요.' }
    $env:OLLAMA_IMAGE = $script:CpuImageTag
    if ($cached.ExitCode -ne 0) { $script:CpuArchiveImport = $file }
}

function Import-LocalCpuArchive {
    if (-not $script:CpuArchiveImport) { return }
    if ((Get-FileHash -LiteralPath $script:CpuArchiveImport -Algorithm SHA256).Hash -ine $script:CpuArchiveSha) { throw 'CPU 이미지 SHA-256이 배포본과 다릅니다. 같은 릴리스의 파일을 다시 받으세요.' }
    Say '검증한 CPU 경량 이미지를 Docker에 등록합니다.'
    Invoke-Docker load --input $script:CpuArchiveImport
    $loaded = Invoke-RequirementsNative $script:Docker @('image', 'inspect', '--format', '{{.Id}}', $script:CpuImageTag)
    if ($loaded.ExitCode -ne 0 -or $loaded.Output -cne $script:CpuImageId) { throw '등록된 CPU 이미지의 식별 해시가 배포본과 다릅니다.' }
    $script:CpuArchiveImport = ''
}

function Set-OllamaImage([string]$Mode) {
    $script:CpuArchiveImport = ''
    $env:ACCELERATOR = $Mode
    $env:ALGENT_GPU_NAME = ''
    if ($Mode -eq 'nvidia') { $env:ALGENT_GPU_NAME = $script:RequirementsReport.Host.Gpu.Selected.Name }
    $env:OLLAMA_IMAGE = Read-Setting 'OLLAMA_IMAGE' 'ollama/ollama:0.40.7'
    if ($Mode -eq 'cpu') {
        $cpuImage = Read-Setting 'DEPLOY_CPU_IMAGE' ''
        if ($cpuImage) { $env:OLLAMA_IMAGE = $cpuImage }
        elseif ($env:OLLAMA_IMAGE -eq 'ollama/ollama:0.40.7') { Select-LocalCpuArchive }
    }
}

function Get-PreflightProject {
    if ($env:COMPOSE_PROJECT_NAME) { return $env:COMPOSE_PROJECT_NAME }
    return Read-Setting 'COMPOSE_PROJECT_NAME' 'algae-agent'
}

function Test-SelectedModelResident {
    $project = Get-PreflightProject
    $containers = Invoke-RequirementsNative $script:Docker @('ps', '-q', '--filter', "label=com.docker.compose.project=$project", '--filter', 'label=com.docker.compose.service=ollama')
    if ($containers.ExitCode -ne 0 -or $containers.Output -notmatch '^[0-9a-f]{12,64}$') { return $false }
    $id = $containers.Output
    $devices = Invoke-RequirementsNative $script:Docker @('inspect', '--format', '{{range .HostConfig.DeviceRequests}}{{range .DeviceIDs}}{{println .}}{{end}}{{end}}', $id)
    if ($devices.ExitCode -ne 0 -or $devices.Output -cne $env:NVIDIA_DEVICE_ID) { return $false }
    $models = Invoke-RequirementsNative $script:Docker @('exec', $id, 'ollama', 'ps')
    return ($models.ExitCode -eq 0 -and $models.Output -match '(?m)^exaone3\.5:7\.8b[^\r\n]*GPU')
}

function Select-Accelerator([string]$Requested) {
    if ($Requested -eq 'cpu') { return 'cpu' }
    $gpu = $script:RequirementsReport.Host.Gpu
    $reason = ''
    if ($null -eq $gpu.Selected -or $null -eq $gpu.Selected.FreeGiB) { $reason = '선택한 NVIDIA 장치·드라이버 또는 남은 VRAM을 확인할 수 없습니다.' }
    elseif ($gpu.Selected.FreeGiB -lt $script:GpuVramMin -and -not (Test-SelectedModelResident)) {
        $reason = "선택한 GPU의 남은 VRAM $($gpu.Selected.FreeGiB)GiB가 배포 정책 $($script:GpuVramMin)GiB에 미달합니다."
    }
    if (-not $reason) { return 'nvidia' }
    if ($Requested -eq 'nvidia') { throw "$reason 드라이버·장치 번호를 확인하거나 .env에 ACCELERATOR=cpu를 선택하세요." }
    Say "$reason CPU 설치 기준을 확인합니다."
    return 'cpu'
}

function Report-PreflightLimit([string]$Message) {
    if ($script:SkipPreflight -eq '1') { Say "[사용자 설정] $Message"; return }
    throw "$Message 설정을 확인하고 다시 시작하세요. 측정 예외를 직접 허용하려면 .env에서 DEPLOY_SKIP_PREFLIGHT=1을 선택하세요."
}

function Get-ServiceLimits([string]$Mode) {
    $arguments = @('compose', '--project-directory', $Root, '--env-file', (Join-Path $Root '.env'), '-f', (Join-Path $Root 'compose.yaml'))
    if ($Mode -eq 'nvidia') { $arguments += @('-f', (Join-Path $Root 'compose.gpu.yaml')) }
    $config = Invoke-RequirementsNative $script:Docker ($arguments + @('config', '--format', 'json'))
    if ($config.ExitCode -ne 0) { Report-PreflightLimit 'Compose 서비스별 메모리 제한을 읽지 못했습니다.'; return 'none' }
    $services = ($config.Output | ConvertFrom-Json).services
    $limits = @()
    foreach ($name in @('app', 'ollama')) {
        foreach ($value in @($services.$name.mem_limit, $services.$name.deploy.resources.limits.memory)) {
            if ($null -ne $value) { $limits += ($name + '=' + $value) }
        }
    }
    if ($limits.Count -eq 0) { return 'none' }
    return ($limits -join ' ')
}

function Test-DeploymentCapacity([string]$Mode) {
    $minimum = $script:CpuRamMin
    if ($Mode -eq 'nvidia') { $minimum = $script:GpuRamMin }
    $available = $script:RequirementsReport.Docker.MemoryBytes
    if ($null -eq $available -or $available -le 0) { Report-PreflightLimit 'Docker의 메모리 할당량을 확인할 수 없습니다.' }
    elseif ($available -lt ($minimum * 1GB)) { Report-PreflightLimit ("Docker/WSL 메모리 {0:N1}GiB는 {1} 설치 정책 {2}GiB에 미달합니다. WSL 설정에서 할당량을 확인하세요." -f ($available / 1GB), $Mode, $minimum) }
    Set-OllamaImage $Mode
    $image = Invoke-RequirementsNative $script:Docker @('image', 'inspect', '--format', '{{.Id}}', $env:OLLAMA_IMAGE)
    $cached = '0'
    if ($image.ExitCode -eq 0) {
        Say "Ollama 이미지를 캐시에서 재사용합니다 ($env:OLLAMA_IMAGE)."
        $version = (Get-Content -LiteralPath (Join-Path $Root 'VERSION') -Raw).Trim()
        $app = Invoke-RequirementsNative $script:Docker @('image', 'inspect', '--format', '{{.Id}}', "algae-agent-app:$version")
        if ($app.ExitCode -eq 0) { $cached = '1' }
    } elseif ($script:CpuArchiveImport) {
        Say '로컬 CPU 경량 아카이브를 사용합니다 (추가 이미지 전송 0바이트).'
    } elseif ($env:OLLAMA_IMAGE -eq 'ollama/ollama:0.40.7') {
        Say 'Ollama 이미지 다운로드 예정 (linux/amd64 압축 약 3.37GB, 공통 레이어는 재사용).'
    } else { Say "선택 이미지 다운로드 예정: $env:OLLAMA_IMAGE (크기는 해당 배포에 따름)." }
    $project = Get-PreflightProject
    $volume = Invoke-RequirementsNative $script:Docker @('volume', 'ls', '-q', '--filter', "label=com.docker.compose.project=$project", '--filter', 'label=com.docker.compose.volume=ollama-models')
    if ($volume.ExitCode -ne 0) { Report-PreflightLimit 'Docker 모델 볼륨을 식별할 수 없습니다.'; return }
    $mount = '/models'  # Anonymous scratch volume is deleted by docker run --rm.
    $expectedVolume = $project + '_ollama-models'
    if (($volume.Output -split '\r?\n') -ccontains $expectedVolume) { $mount = $expectedVolume + ':/models:ro' }
    Say 'Docker 데이터·모델 볼륨의 여유 공간을 검사합니다 (소형 검사 이미지 busybox:1.37.0).'
    $source = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'resource-probe.sh')).Replace("`r", '')
    $models = (Get-Content -LiteralPath (Join-Path $Root 'config/models.json') -Raw | ConvertFrom-Json).models
    $llmDigest = ($models | Where-Object { $_.role -eq 'llm' }).digest
    $embedDigest = ($models | Where-Object { $_.role -eq 'embedding' }).digest
    $serviceLimits = Get-ServiceLimits $Mode
    $probe = Invoke-RequirementsNative $script:Docker @('run', '--rm', '--network', 'none', '--read-only', '-i', '-v', $mount, 'busybox:1.37.0', 'sh', '-s', '--', [string]$minimum, [string]$script:DiskMin, $cached, $llmDigest, $embedDigest, $serviceLimits) -InputText $source
    $summary = $probe.Output.Replace('CACHE=candidate','설치 기록 있음 (해시 확인 예정)').Replace('DOWNLOAD_ESTIMATE=','처음 받을 경우 약 ')
    $summary = $summary.Replace('RAM_MIN=','메모리 정책=').Replace('DISK_MIN=','디스크 정책=').Replace('MODEL_CACHE=','설치 기록=')
    Say ('Docker 점검: ' + $summary.Replace(' MIN=',' 필요=').Replace('LIMIT=','서비스 한도=').Replace('RAM=','허용 메모리=').Replace('FREE=','현재 여유 메모리=').Replace('DISK=','저장소 여유='))
    switch ($probe.ExitCode) {
        0 {}
        21 { Report-PreflightLimit "컨테이너 메모리가 정책 ${minimum}GiB에 미달합니다." }
        22 { Report-PreflightLimit 'Docker 이미지·모델 저장소에 여유 공간이 부족합니다. Docker 데이터 디스크의 여유를 확보하세요.' }
        24 { Report-PreflightLimit 'Compose 서비스별 메모리 제한이 정책 미달 또는 확인 불가입니다. app·ollama의 mem_limit 또는 deploy.resources.limits.memory를 확인하세요.' }
        23 { Report-PreflightLimit '현재 컨테이너에서 사용 가능한 메모리가 1GiB 미만입니다. 다른 작업을 확인하세요.' }
        default { Report-PreflightLimit '검사 컨테이너에서 자원을 측정하지 못했습니다. Docker 연결·소형 이미지 다운로드를 확인하세요.' }
    }
}

function Initialize-Hardware([string]$Requested) {
    $script:CpuRamMin = Get-PreflightLimit DEPLOY_CPU_MIN_GIB 12
    $script:GpuRamMin = Get-PreflightLimit DEPLOY_GPU_MIN_GIB 8
    $script:GpuVramMin = Get-PreflightLimit DEPLOY_GPU_VRAM_MIN_GIB 8
    $script:DiskMin = Get-PreflightLimit DEPLOY_DISK_MIN_GIB 12
    $script:SkipPreflight = Read-Setting DEPLOY_SKIP_PREFLIGHT 0
    if ($script:SkipPreflight -cnotin @('0', '1')) { throw 'DEPLOY_SKIP_PREFLIGHT에는 0 또는 1을 입력하세요.' }
    $mode = Select-Accelerator $Requested
    Test-DeploymentCapacity $mode
    if ($mode -eq 'nvidia') {
        $device = Invoke-RequirementsNative $script:Docker @('run', '--rm', '--network', 'none', '--read-only', '--gpus', "device=$env:NVIDIA_DEVICE_ID", 'busybox:1.37.0', 'sh', '-c', 'test -c /dev/dxg || test -c /dev/nvidiactl')
        if ($device.ExitCode -ne 0) {
            if ($Requested -ne 'auto') { throw 'Docker가 선택한 NVIDIA 장치에 접근할 수 없습니다. WSL 2, GPU 드라이버 또는 ACCELERATOR=cpu 설정을 확인하세요.' }
            Say 'Docker에서 GPU에 접근할 수 없어 CPU 사용 조건을 다시 검사합니다.'
            $mode = 'cpu'
            Test-DeploymentCapacity $mode
        }
    }
    Import-LocalCpuArchive
    Say "선택 모드: $mode (요청: $Requested)."
    return $mode
}

function Set-DeploymentCompose([string]$Mode) {
    $script:ComposeArgs = @('--project-directory', $Root, '--env-file', (Join-Path $Root '.env'), '-f', (Join-Path $Root 'compose.yaml'))
    if ($Mode -eq 'nvidia') { $script:ComposeArgs += @('-f', (Join-Path $Root 'compose.gpu.yaml')) }
    Invoke-Compose config --quiet
}

function Switch-ToCpu {
    Say '선택한 GPU로 모델을 사용할 수 없습니다. CPU 사용 기준을 다시 검사합니다.'
    if ($script:StartedOllamaHere) {
        $project = Get-PreflightProject
        $app = Invoke-RequirementsNative $script:Docker @('ps', '-q', '--filter', "label=com.docker.compose.project=$project", '--filter', 'label=com.docker.compose.service=app')
        if ($app.ExitCode -eq 0 -and -not $app.Output) { Invoke-Compose stop ollama }
    }
    Test-DeploymentCapacity 'cpu'
    Import-LocalCpuArchive
    Set-DeploymentCompose 'cpu'
    Invoke-Compose up -d ollama
}

function Start-DeploymentOllama([string]$Requested, [string]$Mode) {
    $script:StartedOllamaHere = $false
    if ($Requested -eq 'auto' -and $Mode -eq 'nvidia') {
        $project = Get-PreflightProject
        $prior = Invoke-RequirementsNative $script:Docker @('ps', '-q', '--filter', "label=com.docker.compose.project=$project", '--filter', 'label=com.docker.compose.service=ollama')
        $script:StartedOllamaHere = ($prior.ExitCode -eq 0 -and -not $prior.Output)
    }
    try { Invoke-Compose up -d ollama }
    catch {
        $kind = (Get-DeploymentFailureClassification -Text $script:FailedDockerOutput).Kind
        if ($Requested -ne 'auto' -or $Mode -ne 'nvidia' -or $kind -notin @('gpu', 'gpu_memory')) { throw }
        Switch-ToCpu
    }
}

function Confirm-DeploymentAccelerator([string]$Requested) {
    if ($env:ACCELERATOR -ne 'nvidia') { return }
    Say '선택한 NVIDIA 장치에서 실제 모델 추론을 확인합니다.'
    try { Invoke-Compose run --rm --no-deps app python /opt/deploy/bootstrap.py verify-accelerator }
    catch {
        if ($_.Exception.Data['NativeExitCode'] -ne 42) { throw }
        if ($Requested -ne 'auto') { throw '지정한 GPU에서 모델을 가속하지 못했습니다. 드라이버·VRAM을 확인하거나 ACCELERATOR=cpu를 선택하세요.' }
        Switch-ToCpu
    }
}
