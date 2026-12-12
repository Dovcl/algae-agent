# Windows PowerShell 5.1 compatible. Measurements and diagnostics are read-only.
function Invoke-RequirementsNative([string]$Executable, [string[]]$Arguments, [string]$InputText) {
    $previousPreference = $ErrorActionPreference
    $previousExit = $global:LASTEXITCODE
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $global:LASTEXITCODE = $null
        if ($PSBoundParameters.ContainsKey('InputText')) {
            $output = @($InputText | & $Executable @Arguments 2>&1 | ForEach-Object { $_.ToString() })
        } else {
            $output = @(& $Executable @Arguments 2>&1 | ForEach-Object { $_.ToString() })
        }
        $code = $global:LASTEXITCODE
        if ($null -eq $code) { $code = -1 }
        return [pscustomobject]@{ ExitCode = [int]$code; Output = ($output -join "`n").Trim() }
    } finally { $ErrorActionPreference = $previousPreference; $global:LASTEXITCODE = $previousExit }
}

function Convert-RequirementNumber($Value, [double]$Divisor = 1) {
    if ($null -eq $Value -or [string]::IsNullOrWhiteSpace([string]$Value)) { return $null }
    $parsed = 0.0
    if (-not [double]::TryParse([string]$Value, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$parsed)) { return $null }
    return [Math]::Round(($parsed / $Divisor), 1)
}

function Format-RequirementValue($Value, [string]$Unit = '') {
    if ($null -eq $Value -or [string]::IsNullOrWhiteSpace([string]$Value)) { return '확인 불가' }
    return ([string]$Value + $Unit)
}

function Get-WindowsGpuResources([string]$SelectedGpuId) {
    $gpu = [pscustomobject]@{ State = 'unknown'; SelectedId = $SelectedGpuId; Selected = $null; Devices = @() }
    $command = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
    if (-not $command) {
        try {
            $adapters = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop)
            $names = @($adapters | Where-Object { $_.Name -match 'NVIDIA' } | ForEach-Object { $_.Name })
            if ($names.Count) { $gpu.State = 'tool_unavailable'; $gpu.Devices = @($names | ForEach-Object { [pscustomobject]@{ Name = $_ } }) }
            else { $gpu.State = 'not_detected' }
        } catch { $gpu.State = 'unknown' }
        return $gpu
    }
    $result = Invoke-RequirementsNative -Executable $command.Source -Arguments @(
        '--query-gpu=index,uuid,name,memory.total,memory.free,driver_version', '--format=csv,noheader,nounits')
    if ($result.ExitCode -ne 0) { $gpu.State = 'query_failed'; return $gpu }
    try {
        foreach ($row in @($result.Output | ConvertFrom-Csv -Header Index,UUID,Name,TotalMiB,FreeMiB,Driver)) {
            $index = ([string]$row.Index).Trim()
            if ($index -notmatch '^\d+$') { continue }
            $device = [pscustomobject]@{
                Index = $index; UUID = ([string]$row.UUID).Trim(); Name = ([string]$row.Name).Trim()
                TotalGiB = Convert-RequirementNumber $row.TotalMiB 1024
                FreeGiB = Convert-RequirementNumber $row.FreeMiB 1024
                Driver = ([string]$row.Driver).Trim()
            }
            $gpu.Devices += $device
            if ($SelectedGpuId -ceq $device.Index -or $SelectedGpuId -ceq $device.UUID) { $gpu.Selected = $device }
        }
        if ($gpu.Devices.Count -eq 0) { $gpu.State = 'not_detected' }
        elseif ($null -eq $gpu.Selected) { $gpu.State = 'selected_not_found' }
        else { $gpu.State = 'selected' }
    } catch { $gpu.State = 'unknown' }
    return $gpu
}

function Get-WindowsHostResources([string]$Root, [string]$Accelerator, [string]$SelectedGpuId) {
    $hostInfo = [pscustomobject]@{
        TotalMemoryGiB = $null; AvailableMemoryGiB = $null; PhysicalCores = $null; LogicalProcessors = $null
        CpuNames = @(); DeploymentDrive = $null; DeploymentDriveFreeGiB = $null; DockerDiskFreeGiB = $null
        Gpu = [pscustomobject]@{ State = 'not_requested'; SelectedId = $SelectedGpuId; Selected = $null; Devices = @() }
    }
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $hostInfo.TotalMemoryGiB = Convert-RequirementNumber $os.TotalVisibleMemorySize (1024 * 1024)
        $hostInfo.AvailableMemoryGiB = Convert-RequirementNumber $os.FreePhysicalMemory (1024 * 1024)
    } catch {}
    try {
        $cpus = @(Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop)
        $cores = ($cpus | Measure-Object -Property NumberOfCores -Sum).Sum
        $logical = ($cpus | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
        if ($cores -gt 0) { $hostInfo.PhysicalCores = [int]$cores }
        if ($logical -gt 0) { $hostInfo.LogicalProcessors = [int]$logical }
        $hostInfo.CpuNames = @($cpus | ForEach-Object { $_.Name } | Sort-Object -Unique)
    } catch {}
    try {
        $drive = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Root))
        $hostInfo.DeploymentDrive = $drive
        $driveInfo = New-Object IO.DriveInfo($drive)
        if ($driveInfo.IsReady) { $hostInfo.DeploymentDriveFreeGiB = Convert-RequirementNumber $driveInfo.AvailableFreeSpace 1GB }
    } catch {}
    if ($Accelerator -in @('auto', 'nvidia')) { $hostInfo.Gpu = Get-WindowsGpuResources -SelectedGpuId $SelectedGpuId }
    return $hostInfo
}

function Save-WindowsRequirementReport($Report) {
    try {
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent $Report.ReportPath) -Force)
        $encoding = New-Object Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($Report.ReportPath, ($Report | ConvertTo-Json -Depth 8), $encoding)
    } catch { Write-Host '[안내] 사양 보고서를 저장하지 못했습니다. 화면의 안내를 확인해 주세요.' -ForegroundColor Yellow }
}

function Show-WindowsRequirements([string]$Root, [string]$Accelerator, [string]$SelectedGpuId = '0') {
    $report = [pscustomobject]@{
        SchemaVersion = 1; StartedAtUtc = [DateTimeOffset]::UtcNow.ToString('o'); Accelerator = $Accelerator
        Host = Get-WindowsHostResources -Root $Root -Accelerator $Accelerator -SelectedGpuId $SelectedGpuId
        Docker = [pscustomobject]@{ Available = $false; MemoryGiB = $null; MemoryBytes = $null; LogicalProcessors = $null; OSType = $null; DiskFreeGiB = $null }
        Warnings = @(); CurrentBuildLogPath = $null; Failure = $null
        ReportPath = Join-Path $Root ('.runtime/requirements-report-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
    }
    Write-Host "`n[ALGENT 시작 전 사양 안내]" -ForegroundColor Cyan
    Write-Host '실행 환경: Docker Desktop이 지원하는 64비트 Windows, BIOS/UEFI 가상화, WSL 2(패키지 2.1.5 이상), Docker의 Linux 컨테이너 모드.'
    Write-Host '첫 설치에는 인터넷이 필요합니다. 모델 약 6GB와 컨테이너 이미지를 내려받으며 실제 용량은 구성에 따라 달라집니다.'
    Write-Host 'WSL/Docker 자동 설치 중 Windows 관리자 확인(UAC)이나 재부팅이 필요할 수 있습니다.'
    Write-Host '권장 구성: PC RAM 32GB, CPU 물리 6코어, SSD 여유 50GB. NVIDIA 사용 시 VRAM 16GB를 권장합니다.'
    Write-Host 'Docker/WSL에 보이는 메모리는 16GB 정도를 권장합니다. 이 수치는 사용 편의를 위한 추정 권장치이며 실행 최저 사양이 아닙니다.'
    Write-Host ('현재 PC 메모리: 총 {0} / 현재 여유 {1}' -f (Format-RequirementValue $report.Host.TotalMemoryGiB 'GiB'), (Format-RequirementValue $report.Host.AvailableMemoryGiB 'GiB'))
    Write-Host ('현재 CPU: 물리 {0} / 논리 {1}' -f (Format-RequirementValue $report.Host.PhysicalCores '코어'), (Format-RequirementValue $report.Host.LogicalProcessors '개'))
    if ($report.Host.CpuNames.Count) { Write-Host ('CPU 이름: ' + ($report.Host.CpuNames -join ', ')) }
    Write-Host ('배포 폴더 드라이브 {0} 여유: {1} (SSD 여부는 별도 확인)' -f $report.Host.DeploymentDrive, (Format-RequirementValue $report.Host.DeploymentDriveFreeGiB 'GiB'))
    Write-Host 'Docker 데이터 디스크/WSL 가상 디스크 여유: 확인 불가. 배포 폴더 드라이브의 여유와 다를 수 있습니다.'
    # Leave a margin for OS-reserved memory on nominal 32GB machines.
    if ($null -ne $report.Host.TotalMemoryGiB -and $report.Host.TotalMemoryGiB -lt 30) { $report.Warnings += 'PC 메모리가 32GB 권장 구성보다 적습니다. Docker 실할당을 확인한 뒤 설치 가능 여부를 판단합니다.' }
    if ($null -ne $report.Host.AvailableMemoryGiB -and $report.Host.AvailableMemoryGiB -lt 4) { $report.Warnings += '현재 여유 메모리가 4GiB 미만입니다. 다른 프로그램을 종료하면 도움이 될 수 있습니다.' }
    if ($null -ne $report.Host.PhysicalCores -and $report.Host.PhysicalCores -lt 6) { $report.Warnings += 'CPU 물리 코어 수가 권장 구성보다 적어 첫 설치와 CPU 추론이 느릴 수 있습니다.' }
    if ($null -ne $report.Host.DeploymentDriveFreeGiB -and $report.Host.DeploymentDriveFreeGiB -lt 50) { $report.Warnings += '배포 폴더 드라이브 여유가 50GiB 미만입니다. Docker가 저장되는 드라이브의 여유도 별도로 확인해 주세요.' }
    if ($Accelerator -in @('auto', 'nvidia')) {
        $gpu = $report.Host.Gpu
        foreach ($device in $gpu.Devices) {
            if ($null -ne $device.Index) {
                Write-Host ('감지 GPU {0}: {1}, VRAM 총 {2} / 여유 {3}, 드라이버 {4}' -f $device.Index, $device.Name, (Format-RequirementValue $device.TotalGiB 'GiB'), (Format-RequirementValue $device.FreeGiB 'GiB'), $device.Driver)
            } else { Write-Host ('감지된 NVIDIA 장치: ' + $device.Name + ' (VRAM/드라이버 상태 확인 불가)') }
        }
        if ($gpu.State -eq 'selected') {
            Write-Host ('이번 배포의 선택 GPU: ' + $gpu.SelectedId + ' / ' + $gpu.Selected.Name)
            if ($null -ne $gpu.Selected.TotalGiB -and $gpu.Selected.TotalGiB -lt 15) { $report.Warnings += '선택 GPU의 VRAM이 16GB 권장 구성보다 적습니다. VRAM 수치만으로 실행을 차단하지 않습니다.' }
        } elseif ($gpu.State -eq 'selected_not_found') { $report.Warnings += "NVIDIA 장치는 감지되지만 선택한 GPU '$SelectedGpuId'를 찾지 못했습니다. .env의 NVIDIA_DEVICE_ID를 확인해 주세요." }
        elseif ($gpu.State -eq 'not_detected') { $report.Warnings += '현재 Windows 조회에서 NVIDIA 장치가 감지되지 않았습니다. 하드웨어 부재를 단정하지 않으며 드라이버/장치 관리자도 확인해 주세요.' }
        else { $report.Warnings += '선택 GPU의 VRAM과 드라이버 상태를 확인하지 못했습니다. nvidia-smi와 NVIDIA 드라이버 설치 상태를 확인해 주세요.' }
    } else { Write-Host '현재 CPU 모드입니다. NVIDIA GPU는 필수가 아닙니다.' }
    foreach ($warning in $report.Warnings) { Write-Host ('[권장 사항] ' + $warning) -ForegroundColor Yellow }
    Save-WindowsRequirementReport -Report $report
    return $report
}

function Add-DockerRequirements($Report, [string]$DockerExecutable) {
    try {
        $result = Invoke-RequirementsNative -Executable $DockerExecutable -Arguments @('info', '--format', '{{json .}}')
        if ($result.ExitCode -ne 0) { throw 'Docker information unavailable.' }
        $info = $result.Output | ConvertFrom-Json
        $Report.Docker.Available = $true
        $Report.Docker.MemoryBytes = $info.MemTotal
        $Report.Docker.MemoryGiB = Convert-RequirementNumber $info.MemTotal 1GB
        $Report.Docker.LogicalProcessors = Convert-RequirementNumber $info.NCPU
        $Report.Docker.OSType = [string]$info.OSType
    } catch { $Report.Docker.Available = $false }
    Write-Host "`n[Docker/WSL 실행 환경]" -ForegroundColor Cyan
    Write-Host ('Docker 엔진에 보이는 메모리: {0} / 논리 CPU: {1} / 컨테이너 OS: {2}' -f (Format-RequirementValue $Report.Docker.MemoryGiB 'GiB'), (Format-RequirementValue $Report.Docker.LogicalProcessors '개'), (Format-RequirementValue $Report.Docker.OSType))
    Write-Host 'PC 전체 메모리와 Docker/WSL에서 사용할 수 있는 메모리는 서로 다릅니다. 위 값은 Docker 엔진이 보고한 값입니다.'
    if ($null -ne $Report.Docker.MemoryGiB -and $Report.Docker.MemoryGiB -lt 15) {
        $Report.Warnings += 'Docker/WSL 메모리가 16GB 권장량보다 적습니다. 필요하면 Docker Desktop 또는 WSL의 메모리 설정을 확인해 주세요.'
        Write-Host ('[권장 사항] ' + $Report.Warnings[-1]) -ForegroundColor Yellow
    }
    if ($Report.Docker.OSType -and $Report.Docker.OSType -ne 'linux') { Write-Host '[안내] 이 배포는 Linux 컨테이너를 사용합니다. Docker Desktop의 Linux 컨테이너 모드가 필요합니다.' -ForegroundColor Yellow }
    Save-WindowsRequirementReport -Report $Report
}

function Get-DeploymentFailureClassification([string]$Text, [bool]$OomKilled = $false, [int]$ExitCode = 1) {
    $kind = 'unknown'; $confirmed = $false
    $reason = '현재 정보만으로 사양 부족을 확인할 수 없습니다.'
    $action = '이번 실행 로그의 첫 ERROR와 Docker 상태를 확인해 주세요. 종료 코드나 시간 초과만으로 RAM 부족을 단정하지 않습니다.'
    if ($OomKilled -or $Text -match '(?i)out of memory|CUDA_ERROR_OUT_OF_MEMORY|cudaMalloc[^\r\n]*failed|failed to allocate CUDA\d* buffer|cannot allocate memory|memory allocation failed|\bMemoryError\b|std::bad_alloc|\bENOMEM\b|requires more (system|GPU) memory[^\r\n]*than (is )?available|not enough (system )?memory|insufficient (system )?memory|not enough VRAM') {
        $kind = 'memory'; $confirmed = $true; $reason = '메모리 부족을 나타내는 오류가 확인되었습니다.'
        $action = '다른 프로그램을 종료하고 PC의 여유 RAM과 Docker/WSL에 할당된 메모리를 확인해 주세요. 두 메모리 수치는 서로 다릅니다.'
        if (-not $OomKilled -and $Text -match '(?i)CUDA[^\r\n]*out of memory|GPU[^\r\n]*out of memory|CUDA_ERROR_OUT_OF_MEMORY|cudaMalloc[^\r\n]*failed|failed to allocate CUDA\d* buffer|not enough VRAM|requires more GPU memory') {
            $kind = 'gpu_memory'; $reason = '선택 GPU의 VRAM 부족을 나타내는 오류가 확인되었습니다.'
            $action = '선택 GPU에서 실행 중인 다른 작업을 확인하거나 .env에서 ACCELERATOR=cpu로 바꾸어 다시 실행해 주세요. RAM 증설만으로 VRAM 부족이 해결되지는 않습니다.'
        }
    } elseif ($Text -match '(?i)no space left on device|\bENOSPC\b|disk quota exceeded') {
        $kind = 'storage'; $confirmed = $true; $reason = '저장 공간, 디스크 할당량 또는 파일 시스템 자원 부족 오류가 확인되었습니다.'
        $action = 'Docker 데이터 디스크/WSL 가상 디스크가 있는 드라이브의 여유, 디스크 할당량과 inode 상태를 확인해 주세요. 배포 폴더 드라이브의 여유만으로 판단할 수 없습니다. 자동 삭제는 수행하지 않습니다.'
        if ($Text -match '(?i)file watchers|inotify') { $kind = 'resource_limit'; $reason = '파일 감시자(inotify) 자원 한도 오류가 확인되었습니다.'; $action = '파일 감시자 한도를 확인해 주세요. 이 ENOSPC 오류는 디스크 용량 부족과 다를 수 있습니다.' }
    } elseif ($Text -match '(?i)could not select device driver[^\r\n]*gpu|no compatible gpus|no CUDA-capable device|couldn.t communicate with the NVIDIA driver|NVIDIA-SMI has failed|nvidia-container-cli[^\r\n]*(initialization error|driver|no devices)|CUDA driver version is insufficient|unknown runtime specified[^\r\n]*nvidia|invalid device ordinal') {
        $kind = 'gpu'; $confirmed = $true; $reason = 'NVIDIA GPU/드라이버 또는 컨테이너 GPU 연결 오류가 확인되었습니다.'
        $action = '.env의 NVIDIA_DEVICE_ID, Windows NVIDIA 드라이버, WSL GPU 지원과 Docker의 GPU 연결을 확인해 주세요. GPU 없이 실행하려면 ACCELERATOR=cpu를 사용하세요.'
    } elseif ($Text -match '(?i)HCS_E_HYPERV_NOT_INSTALLED|0x80370102|hardware virtualization (is )?(not enabled|disabled|not supported)|virtualization (support is |is )?disabled|WSL ?2 is not supported with your current machine configuration|Virtual Machine Platform[^\r\n]*(disabled|not enabled)') {
        $kind = 'virtualization'; $confirmed = $true; $reason = 'WSL/가상화 기능을 사용할 수 없다는 오류가 확인되었습니다.'
        $action = 'BIOS/UEFI 가상화, Windows Virtual Machine Platform, WSL 설치 및 재부팅 여부를 확인해 주세요. BIOS 설정은 자동 변경하지 않습니다.'
    } elseif ($Text -match '(?i)\billegal instruction\b|\bSIGILL\b') {
        $kind = 'cpu_instruction'; $confirmed = $true; $reason = 'CPU 명령어 실행 오류가 확인되었습니다. CPU 고장이나 RAM 부족을 의미한다고 단정하지 않습니다.'
        $action = 'PC의 CPU 아키텍처와 Docker 이미지의 amd64/arm64 호환성, 라이브러리의 CPU 명령어 지원을 확인해 주세요.'
    } elseif ($Text -match '(?i)CERTIFICATE_VERIFY_FAILED|self.signed certificate|unable to get local issuer|certificate verify failed|unknown certificate authority|SSL certificate problem') {
        $kind = 'tls'; $reason = '인증서 검증 오류가 확인되었습니다. 하드웨어 사양 부족으로 분류하지 않습니다.'
        $action = '학교/회사 네트워크의 승인된 CA와 certificates/custom 또는 WINDOWS_CA_MODE 설정을 확인해 주세요. TLS 검증은 끄지 않습니다.'
    } elseif ($Text -match '(?i)could not resolve host|temporary failure in name resolution|name or service not known|network is unreachable|connection refused|connection timed out|ProxyError|ReadTimeout') {
        $kind = 'network'; $reason = '네트워크/프록시 연결 오류가 확인되었습니다. RAM 부족으로 분류하지 않습니다.'
        $action = '인터넷 연결, DNS, 프록시 및 방화벽 정책을 확인해 주세요.'
    } elseif ($ExitCode -eq 137 -or $Text -match '(?i)(exit|code)[^\r\n]*\b137\b') {
        $kind = 'exit_137'; $reason = '종료 코드 137이 확인되었지만 메모리 부족 증거는 아직 없습니다.'
        $action = 'Docker OOMKilled 상태와 현재 실행 로그를 함께 확인해야 합니다. 강제 종료도 같은 종료 코드를 만들 수 있습니다.'
    } elseif ($Text -match '(?i)timed out|timeout|시간 초과') {
        $kind = 'timeout'; $reason = '준비 시간 초과가 확인되었지만 RAM 부족으로 단정할 수 없습니다.'
        $action = '첫 모델 준비 시간과 현재 로그를 확인해 주세요. 네트워크, 초기화 오류, CPU 속도 등 여러 원인이 있을 수 있습니다.'
    }
    return [pscustomobject]@{ Kind = $kind; ConfirmedResourceIssue = $confirmed; Reason = $reason; Action = $action }
}

function Get-CurrentDeploymentEvidence($Report, [string]$Phase, [string]$DockerExecutable, [string[]]$ComposeArguments) {
    $evidence = [pscustomobject]@{ OomKilled = $false; Text = ''; ContainerExitCodes = @() }
    $services = @()
    if ($Phase -in @('ollama', 'models')) { $services = @('ollama') }
    if ($Phase -in @('app', 'readiness', 'idle-monitor')) { $services = @('app', 'ollama') }
    if (-not $DockerExecutable -or $services.Count -eq 0) { return $evidence }
    try { $started = [DateTimeOffset]::Parse($Report.StartedAtUtc) } catch { return $evidence }
    foreach ($service in $services) {
        try {
            $ids = Invoke-RequirementsNative -Executable $DockerExecutable -Arguments (@('compose') + $ComposeArguments + @('ps', '-a', '-q', $service))
            foreach ($id in @($ids.Output -split '\r?\n' | Where-Object { $_ -cmatch '^[a-f0-9]{64}$' })) {
                if ($ids.ExitCode -ne 0) { continue }
                $inspection = Invoke-RequirementsNative -Executable $DockerExecutable -Arguments @('inspect', '--format', '{{json .State}}', $id)
                if ($inspection.ExitCode -ne 0) { continue }
                $state = $inspection.Output | ConvertFrom-Json
                $finished = [DateTimeOffset]::MinValue
                if ($state.FinishedAt -is [DateTime]) { $finished = [DateTimeOffset]$state.FinishedAt }
                elseif ($state.FinishedAt) { [void][DateTimeOffset]::TryParse([string]$state.FinishedAt, [ref]$finished) }
                if ($finished -ge $started -and -not $state.Running) {
                    if ($state.OOMKilled -eq $true) { $evidence.OomKilled = $true }
                    $evidence.ContainerExitCodes += [int]$state.ExitCode
                    if ($state.Error) { $evidence.Text += "`n" + [string]$state.Error }
                }
            }
            $logs = Invoke-RequirementsNative -Executable $DockerExecutable -Arguments (@('compose') + $ComposeArguments + @(
                'logs', '--no-color', '--timestamps', '--since', $Report.StartedAtUtc, '--tail', '80', $service))
            if ($logs.ExitCode -eq 0) { $evidence.Text += "`n" + $logs.Output }
        } catch { }
    }
    return $evidence
}

function Show-RequirementsFailureDialog([string]$Reason, [string]$Action, [string]$ReportPath) {
    if ($env:ALGAE_NO_DIALOG -eq '1' -or -not [Environment]::UserInteractive -or [Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        [void][Windows.Forms.MessageBox]::Show(($Reason + "`n`n" + $Action + "`n`n진단 보고서: " + $ReportPath),
            'ALGENT 실행 환경 확인', [Windows.Forms.MessageBoxButtons]::OK, [Windows.Forms.MessageBoxIcon]::Warning)
    } catch { }
}

function Report-DeploymentFailure($Report, [string]$Phase, [string]$Message, [int]$ExitCode,
    [string]$BuildLogPath, [string]$CurrentCommandOutput, [string]$DockerExecutable, [string[]]$ComposeArguments) {
    if ($null -eq $Report) { return }
    $text = $Message + "`n" + $CurrentCommandOutput
    $usedBuildLog = $null
    # Never search for a latest log: only this attempt's explicit build file may
    # be read, and only when the failure actually occurred during the build.
    if ($Phase -eq 'build' -and $BuildLogPath -and $BuildLogPath -ceq $Report.CurrentBuildLogPath) {
        try {
            $file = Get-Item -LiteralPath $BuildLogPath -ErrorAction Stop
            if ($file.LastWriteTimeUtc -ge ([DateTimeOffset]::Parse($Report.StartedAtUtc)).UtcDateTime) {
                $text += "`n" + [IO.File]::ReadAllText($file.FullName)
                $usedBuildLog = $file.FullName
            }
        } catch { }
    }
    # The failed command is the primary evidence. An earlier container warning
    # in this attempt must not replace an explicit TLS, GPU, or storage error.
    $diagnosis = Get-DeploymentFailureClassification -Text $text -ExitCode $ExitCode
    $evidence = Get-CurrentDeploymentEvidence -Report $Report -Phase $Phase -DockerExecutable $DockerExecutable -ComposeArguments $ComposeArguments
    if ($diagnosis.Kind -in @('unknown', 'timeout', 'exit_137')) {
        $containerDiagnosis = Get-DeploymentFailureClassification -Text $evidence.Text -OomKilled $evidence.OomKilled -ExitCode $ExitCode
        if ($containerDiagnosis.Kind -ne 'unknown') { $diagnosis = $containerDiagnosis }
    }
    $Report.Failure = [pscustomobject]@{
        Phase = $Phase; ExitCode = $ExitCode; Kind = $diagnosis.Kind; ConfirmedResourceIssue = $diagnosis.ConfirmedResourceIssue
        Reason = $diagnosis.Reason; Action = $diagnosis.Action; BuildLogPath = $usedBuildLog
        CurrentContainerOomKilled = $evidence.OomKilled; CurrentContainerExitCodes = $evidence.ContainerExitCodes
    }
    Save-WindowsRequirementReport -Report $Report
    Write-Host ("`n[실행 안내] " + $diagnosis.Reason) -ForegroundColor Yellow
    Write-Host $diagnosis.Action
    Write-Host ('진단 보고서: ' + $Report.ReportPath)
    if ($usedBuildLog) { Write-Host ('현재 빌드 전체 로그: ' + $usedBuildLog) }
    if ($diagnosis.ConfirmedResourceIssue) { Show-RequirementsFailureDialog -Reason $diagnosis.Reason -Action $diagnosis.Action -ReportPath $Report.ReportPath }
}
