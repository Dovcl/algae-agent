# Mocked requirements/diagnostic tests. Never opens a dialog or installs software.
$ErrorActionPreference = 'Stop'
$Library = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts/windows-requirements.ps1'
$TemporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ('algae requirements tests ' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $TemporaryRoot)
$oldNoDialog = $env:ALGAE_NO_DIALOG
$env:ALGAE_NO_DIALOG = '1'
$script:Passed = 0; $script:Failed = 0

function Assert-True([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Assert-Equal($Actual, $Expected, [string]$Message) { if ($Actual -ne $Expected) { throw "$Message (expected: $Expected; actual: $Actual)" } }
function New-TestReport {
    return [pscustomobject]@{
        StartedAtUtc = [DateTimeOffset]::UtcNow.AddMinutes(-1).ToString('o'); CurrentBuildLogPath = $null
        Host = $null; Docker = $null; Warnings = @(); Failure = $null
        ReportPath = Join-Path $script:CaseRoot 'report.json'
    }
}
function Run-Test([string]$Name, [scriptblock]$Body) {
    $script:CaseRoot = Join-Path $TemporaryRoot ([guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $script:CaseRoot)
    $script:DialogCount = 0
    try {
        & {
            . $Library
            $Root = Split-Path -Parent $PSScriptRoot
            function Invoke-RequirementsNative { throw 'Unmocked native command is forbidden.' }
            function Get-CimInstance { throw 'Unmocked Windows hardware query is forbidden.' }
            function Show-RequirementsFailureDialog { $script:DialogCount++ }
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
    Run-Test 'Engine setting failures identify the offending value before installation' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        function Read-Setting([string]$Key, [string]$Default) {
            if ($Key -ceq $script:InvalidKey) { return 'invalid' }
            return $Default
        }
        foreach ($script:InvalidKey in @('ALGENT_NUM_CTX', 'ALGENT_QUERY_TIMEOUT_SECONDS', 'ALGENT_LLM_CALL_TIMEOUT_SECONDS', 'ALGENT_CPU_THREADS', 'ALGENT_WARMUP')) {
            $errorText = ''
            try { Confirm-EngineSettings } catch { $errorText = $_.Exception.Message }
            Assert-True ($errorText -match $script:InvalidKey) 'Invalid engine setting reached installation.'
        }
    }
    Run-Test 'Eight GiB CPU and unknown Docker RAM stop before any pull' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        $script:CpuRamMin = 12
        $script:SkipPreflight = '0'
        function Read-Setting([string]$Key, [string]$Default) { return $Default }
        foreach ($bytes in @((8GB), $null)) {
            $script:RequirementsReport = [pscustomobject]@{ Docker = [pscustomobject]@{ MemoryBytes = $bytes } }
            $errorText = ''
            try { Test-DeploymentCapacity cpu } catch { $errorText = $_.Exception.Message }
            Assert-True ($errorText -match 'DEPLOY_SKIP_PREFLIGHT') 'Low or unknown RAM bypassed the preflight stop.'
        }
    }
    Run-Test 'GPU probe failure in auto mode rechecks CPU capacity' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        $script:RequirementsReport = [pscustomobject]@{
            Host = [pscustomobject]@{ Gpu = [pscustomobject]@{ Selected = [pscustomobject]@{ Name = 'test GPU'; FreeGiB = 16 } } }
        }
        function Read-Setting([string]$Key, [string]$Default) { return $Default }
        function Say([string]$Message) {}
        function Invoke-RequirementsNative { return [pscustomobject]@{ ExitCode = 1; Output = 'device access failed' } }
        $script:CheckedModes = @()
        function Test-DeploymentCapacity([string]$Mode) { $script:CheckedModes += $Mode }
        Assert-Equal (Initialize-Hardware auto) 'cpu' 'Auto mode did not recover.'
        Assert-Equal ($script:CheckedModes -join ',') 'nvidia,cpu' 'CPU resources were not checked before fallback.'
        $errorText = ''
        try { Initialize-Hardware nvidia | Out-Null } catch { $errorText = $_.Exception.Message }
        Assert-True ($errorText -match 'NVIDIA') 'Explicit GPU request silently downgraded.'
    }
    Run-Test 'GPU model failure downgrades once and unrelated errors propagate' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        function Say([string]$Message) {}
        $env:ACCELERATOR = 'nvidia'
        $script:FallbackCount = 0
        function Switch-ToCpu { $script:FallbackCount++ }
        function Invoke-Compose {
            $failure = New-Object InvalidOperationException('test')
            $failure.Data['NativeExitCode'] = $script:ProbeCode
            throw $failure
        }
        $script:ProbeCode = 42
        Confirm-DeploymentAccelerator auto
        Assert-Equal $script:FallbackCount 1 'No automatic fallback after model GPU failure.'
        $script:ProbeCode = 1
        $errorText = ''
        try { Confirm-DeploymentAccelerator auto } catch { $errorText = $_.Exception.Message }
        Assert-Equal $errorText 'test' 'Original non-GPU failure was lost.'
        Assert-Equal $script:FallbackCount 1 'Non-GPU failure must not trigger a retry.'
    }
    Run-Test 'CPU archive integrity, one-time loading and cached selection' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        $Root = $script:CaseRoot
        $cfg = Join-Path $Root 'config'
        [void](New-Item -ItemType Directory $cfg)
        $name = 'ALGENT-ollama-cpu-linux-amd64.tar.gz'
        $tag = 'algent/ollama-cpu:0.40.7-amd64'
        $file = Join-Path $Root $name
        [IO.File]::WriteAllText($file, 'valid test archive')
        $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        $id = 'b' * 64
        [IO.File]::WriteAllText((Join-Path $cfg 'cpu-image.sha256'), "$hash  $name`n$id  $tag`n")
        $script:LocalId = ''
        $script:Imports = 0
        function Read-Setting([string]$Key, [string]$Default) { return $Default }
        function Say([string]$Message) {}
        function Invoke-Docker { $script:Imports++; $script:LocalId = 'sha256:' + $id }
        function Invoke-RequirementsNative([string]$Executable, [string[]]$Arguments) {
            if ($Arguments[0] -eq 'info') { return [pscustomobject]@{ ExitCode = 0; Output = 'linux/x86_64' } }
            if ($script:LocalId) { return [pscustomobject]@{ ExitCode = 0; Output = $script:LocalId } }
            return [pscustomobject]@{ ExitCode = 1; Output = 'missing' }
        }
        Set-OllamaImage cpu
        Assert-Equal $env:OLLAMA_IMAGE $tag 'Included archive was not selected.'
        [IO.File]::AppendAllText($file, 'damaged')
        $errorText = ''
        try { Import-LocalCpuArchive } catch { $errorText = $_.Exception.Message }
        Assert-True ($errorText -match 'SHA-256' -and $script:Imports -eq 0) 'Damaged archive was imported.'
        [IO.File]::WriteAllText($file, 'valid test archive')
        Import-LocalCpuArchive
        Set-OllamaImage cpu
        Import-LocalCpuArchive
        Assert-Equal $script:Imports 1 'Cached archive was loaded more than once.'
    }
    Run-Test 'Cold start preflight probes model volume and honors low disk' {
        . (Join-Path (Split-Path -Parent $Library) 'windows-preflight.ps1')
        $script:RequirementsReport = [pscustomobject]@{ Docker = [pscustomobject]@{ MemoryBytes = 32GB } }
        $script:CpuRamMin = 12; $script:DiskMin = 12; $script:SkipPreflight = '0'
        $script:MountChecked = $false
        function Select-LocalCpuArchive {}
        function Read-Setting([string]$Key, [string]$Default) { return $Default }
        function Say([string]$Message) {}
        function Invoke-RequirementsNative([string]$Executable, [string[]]$Arguments, [string]$InputText) {
            switch ($Arguments[0]) {
                compose { return [pscustomobject]@{ ExitCode = 0; Output = '{"services":{"app":{},"ollama":{}}}' } }
                image { return [pscustomobject]@{ ExitCode = 1; Output = '' } }
                volume { return [pscustomobject]@{ ExitCode = 0; Output = "unrelated`nalgae-agent_ollama-models" } }
                run {
                    $script:MountChecked = ($Arguments -contains 'algae-agent_ollama-models:/models:ro' -and $InputText -match 'MemAvailable:')
                    return [pscustomobject]@{ ExitCode = 22; Output = 'DISK=3.00GiB' }
                }
                default { throw "Unexpected command: $Arguments" }
            }
        }
        $errorText = ''
        try { Test-DeploymentCapacity cpu } catch { $errorText = $_.Exception.Message }
        Assert-True $script:MountChecked "Existing Docker model volume was not inspected: $errorText"
        Assert-True ($errorText -match '디스크') "Incorrect disk error: $errorText"
    }
    Run-Test 'Korean helper has UTF8 BOM and valid PowerShell syntax' {
        $bytes = [IO.File]::ReadAllBytes($Library)
        Assert-Equal ($bytes[0..2] -join ',') '239,187,191' 'Windows PowerShell 5.1 requires BOM for Korean script text.'
        $tokens = $null; $errors = $null
        [void][Management.Automation.Language.Parser]::ParseFile($Library, [ref]$tokens, [ref]$errors)
        Assert-Equal $errors.Count 0 'Requirements helper contains parser errors.'
    }
    Run-Test 'Unknown measurements remain unknown rather than becoming zero' {
        Assert-True ($null -eq (Convert-RequirementNumber $null)) 'Missing measurements became zero.'
        Assert-True ($null -eq (Convert-RequirementNumber 'N/A')) 'Unsupported measurement became zero.'
        Assert-Equal (Convert-RequirementNumber '0') 0 'Actual zero must remain measurable.'
        $hostInfo = Get-WindowsHostResources -Root $script:CaseRoot -Accelerator cpu -SelectedGpuId 0
        Assert-True ($null -eq $hostInfo.TotalMemoryGiB -and $null -eq $hostInfo.PhysicalCores) 'Unavailable CIM measurements were invented.'
        Assert-True ($null -eq $hostInfo.DockerDiskFreeGiB) 'Deployment-drive free space was mistaken for Docker free space.'
    }
    Run-Test 'Nominal 32GB host and 16GB Docker are not falsely flagged due to reservation' {
        function Get-WindowsHostResources {
            return [pscustomobject]@{
                TotalMemoryGiB = 31.7; AvailableMemoryGiB = 12; PhysicalCores = 6; LogicalProcessors = 12; CpuNames = @('Test CPU')
                DeploymentDrive = 'D:'; DeploymentDriveFreeGiB = 100; DockerDiskFreeGiB = $null
                Gpu = [pscustomobject]@{ State = 'not_requested'; Devices = @() }
            }
        }
        $report = Show-WindowsRequirements -Root $script:CaseRoot -Accelerator cpu
        function Invoke-RequirementsNative { return [pscustomobject]@{ ExitCode = 0; Output = '{"MemTotal":16750372454,"NCPU":8,"OSType":"linux"}' } }
        Add-DockerRequirements -Report $report -DockerExecutable mock
        Assert-Equal $report.Warnings.Count 0 'OS-reserved memory triggered a false low-memory warning.'
        Assert-Equal $report.Host.TotalMemoryGiB 31.7 'Host memory was overwritten by Docker allocation.'
        Assert-Equal $report.Docker.MemoryGiB 15.6 'Docker allocation was not measured separately.'
        Assert-True ($null -eq $report.Docker.DiskFreeGiB) 'Docker disk free space must stay unknown.'
    }
    Run-Test 'Recommended shortfalls warn without blocking startup or displaying a failure dialog' {
        function Get-WindowsHostResources {
            return [pscustomobject]@{
                TotalMemoryGiB = 16; AvailableMemoryGiB = 2; PhysicalCores = 4; LogicalProcessors = 8; CpuNames = @('Test CPU')
                DeploymentDrive = 'D:'; DeploymentDriveFreeGiB = 20; DockerDiskFreeGiB = $null
                Gpu = [pscustomobject]@{ State = 'not_requested'; Devices = @() }
            }
        }
        $report = Show-WindowsRequirements -Root $script:CaseRoot -Accelerator cpu
        Assert-True ($report.Warnings.Count -ge 3) 'Recommended shortfalls should be visible.'
        Assert-Equal $script:DialogCount 0 'A recommendation must not be treated as a confirmed failure.'
        Assert-True ($null -eq $report.Failure) 'Shortfalls were turned into a blocking failure.'
    }
    Run-Test 'GPU measurement reports the selected adapter rather than combining all GPUs' {
        function Get-Command { return [pscustomobject]@{ Source = 'mock-nvidia-smi' } }
        function Invoke-RequirementsNative {
            return [pscustomobject]@{ ExitCode = 0; Output = "0, GPU-aaa, Test Large GPU, 24576, 20000, 555.12`n1, GPU-bbb, Test Small GPU, 8192, 4096, 555.12" }
        }
        $gpu = Get-WindowsGpuResources -SelectedGpuId '1'
        Assert-Equal $gpu.Devices.Count 2 'All detected devices should be listed.'
        Assert-Equal $gpu.Selected.Name 'Test Small GPU' 'Wrong selected GPU.'
        Assert-Equal $gpu.Selected.TotalGiB 8 'GPU VRAM was summed across devices.'
        Assert-Equal $gpu.Selected.FreeGiB 4 'GPU free VRAM is incorrect.'
        Assert-Equal (Get-WindowsGpuResources -SelectedGpuId 'GPU-aaa').Selected.Index '0' 'UUID selection should remain supported.'
        Assert-Equal (Get-WindowsGpuResources -SelectedGpuId '7').State 'selected_not_found' 'Missing selected GPU should be distinguished from missing GPU hardware.'
    }
    Run-Test 'Unavailable GPU tools do not imply absent hardware' {
        function Get-Command { return $null }
        Assert-Equal (Get-WindowsGpuResources -SelectedGpuId 0).State 'unknown' 'A failed query cannot prove that no GPU exists.'
        function Get-CimInstance { return @([pscustomobject]@{ Name = 'Microsoft Basic Display Adapter' }) }
        Assert-Equal (Get-WindowsGpuResources -SelectedGpuId 0).State 'not_detected' 'A successful inventory without NVIDIA should be distinguished from an unreadable inventory.'
    }
    Run-Test 'Exit137 and generic timeouts are not classified as RAM shortages' {
        $exit = Get-DeploymentFailureClassification -Text 'process exited with code 137' -ExitCode 137
        Assert-Equal $exit.Kind 'exit_137' 'Exit137 should remain an unconfirmed termination.'
        Assert-True (-not $exit.ConfirmedResourceIssue) 'Exit137 alone falsely proved OOM.'
        $timeout = Get-DeploymentFailureClassification -Text 'Agent readiness timed out.'
        Assert-Equal $timeout.Kind 'timeout' 'Readiness timeout should remain distinct.'
        Assert-True (-not $timeout.ConfirmedResourceIssue) 'Timeout alone falsely proved OOM.'
    }
    Run-Test 'Explicit memory, GPU, and virtualization errors receive specific guidance' {
        Assert-Equal (Get-DeploymentFailureClassification -Text '' -OomKilled $true).Kind 'memory' 'Docker OOMKilled should be recognized.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'CUDA out of memory').Kind 'gpu_memory' 'GPU VRAM shortage was confused with host RAM.'
        foreach ($case in @(
            @{ Text = 'cudaMalloc failed'; Expected = 'gpu_memory' },
            @{ Text = 'failed to allocate CUDA0 buffer'; Expected = 'gpu_memory' },
            @{ Text = 'MemoryError: unable to allocate array'; Expected = 'memory' }
        )) {
            $allocation = Get-DeploymentFailureClassification -Text $case.Text
            Assert-Equal $allocation.Kind $case.Expected ('Allocation error was misclassified: ' + $case.Text)
            Assert-True $allocation.ConfirmedResourceIssue 'Explicit allocation failure must provide resource guidance.'
        }
        Assert-Equal (Get-DeploymentFailureClassification -Text 'model requires more system memory than is available').Kind 'memory' 'Explicit model memory requirement was ignored.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'could not select device driver with capabilities: [[gpu]]').Kind 'gpu' 'NVIDIA runtime error was ignored.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'HCS_E_HYPERV_NOT_INSTALLED').Kind 'virtualization' 'Virtualization error was ignored.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'If it still fails, check hardware virtualization in BIOS/UEFI.').Kind 'unknown' 'A generic troubleshooting suggestion is not proof of disabled virtualization.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'Illegal instruction (core dumped)').Kind 'cpu_instruction' 'Explicit illegal instruction should receive CPU compatibility guidance.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'process exited with code 132' -ExitCode 132).Kind 'unknown' 'Exit132 alone must not diagnose CPU compatibility.'
    }
    Run-Test 'TLS and network errors are not mislabeled as resource failures' {
        $tls = Get-DeploymentFailureClassification -Text 'CERTIFICATE_VERIFY_FAILED self signed certificate in certificate chain; No matching distribution found'
        Assert-Equal $tls.Kind 'tls' 'Secondary package lookup error hid the certificate failure.'
        Assert-True (-not $tls.ConfirmedResourceIssue) 'TLS failure was mislabeled as a resource issue.'
        $network = Get-DeploymentFailureClassification -Text 'Temporary failure in name resolution'
        Assert-Equal $network.Kind 'network' 'DNS failure was not recognized.'
        Assert-True (-not $network.ConfirmedResourceIssue) 'Network failure was mislabeled as a resource issue.'
    }
    Run-Test 'ENOSPC distinguishes storage from file-watcher limits' {
        Assert-Equal (Get-DeploymentFailureClassification -Text 'No space left on device').Kind 'storage' 'Storage exhaustion was not recognized.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'Disk quota exceeded').Kind 'storage' 'Disk quota exhaustion was not recognized.'
        Assert-Equal (Get-DeploymentFailureClassification -Text 'ENOSPC: System limit for number of file watchers reached').Kind 'resource_limit' 'File-watcher exhaustion was mislabeled as disk capacity.'
    }
    Run-Test 'Only the current build log can drive a diagnosis and raw logs are never copied into reports' {
        $report = New-TestReport
        $oldLog = Join-Path $script:CaseRoot 'old.log'
        [IO.File]::WriteAllText($oldLog, 'out of memory SECRET_SHOULD_NOT_BE_SAVED')
        (Get-Item $oldLog).LastWriteTimeUtc = [DateTime]::UtcNow.AddHours(-1)
        $report.CurrentBuildLogPath = $oldLog
        Report-DeploymentFailure -Report $report -Phase build -Message 'CERTIFICATE_VERIFY_FAILED' -ExitCode 1 -BuildLogPath $oldLog
        Assert-Equal $report.Failure.Kind 'tls' 'A stale OOM log changed this attempt diagnosis.'
        Assert-Equal $script:DialogCount 0 'Stale resource evidence caused a dialog.'
        $current = Join-Path $script:CaseRoot 'current.log'
        [IO.File]::WriteAllText($current, 'cannot allocate memory SECRET_SHOULD_NOT_BE_SAVED')
        $report.CurrentBuildLogPath = $current
        Report-DeploymentFailure -Report $report -Phase build -Message 'build failed' -ExitCode 43 -BuildLogPath $current
        Assert-Equal $report.Failure.Kind 'memory' 'Current explicit OOM was not recognized.'
        Assert-Equal $report.Failure.ExitCode 43 'Original exit code was not retained in the report.'
        Assert-Equal $script:DialogCount 1 'Confirmed resource issue should request a dialog.'
        Assert-True (-not ([IO.File]::ReadAllText($report.ReportPath)).Contains('SECRET_SHOULD_NOT_BE_SAVED')) 'Raw logs or secret data leaked into the concise report.'
        Report-DeploymentFailure -Report $report -Phase certificates -Message 'CERTIFICATE_VERIFY_FAILED' -ExitCode 1 -BuildLogPath $current
        Assert-Equal $report.Failure.Kind 'tls' 'A completed build log was reused for a different failed phase.'
    }
    Run-Test 'Old container OOM state is ignored and only this attempt log interval is queried' {
        $report = New-TestReport
        $script:FinishedAt = [DateTimeOffset]::UtcNow.AddHours(-1).ToString('o')
        $script:LastLogArgs = @()
        function Invoke-RequirementsNative([string]$Executable, [string[]]$Arguments) {
            if ($Arguments[0] -eq 'inspect') {
                $json = @{ OOMKilled = $true; ExitCode = 137; Running = $false; FinishedAt = $script:FinishedAt; Error = '' } | ConvertTo-Json
                return [pscustomobject]@{ ExitCode = 0; Output = $json }
            }
            if ($Arguments -contains 'logs') { $script:LastLogArgs = $Arguments; return [pscustomobject]@{ ExitCode = 0; Output = '' } }
            return [pscustomobject]@{ ExitCode = 0; Output = ('a' * 64) }
        }
        $old = Get-CurrentDeploymentEvidence -Report $report -Phase readiness -DockerExecutable mock -ComposeArguments @()
        Assert-True (-not $old.OomKilled) 'Old OOMKilled state was mistaken for this failure.'
        Assert-True ($script:LastLogArgs -contains $report.StartedAtUtc) 'Container logs were not limited to this attempt.'
        $script:FinishedAt = [DateTimeOffset]::UtcNow.ToString('o')
        $current = Get-CurrentDeploymentEvidence -Report $report -Phase readiness -DockerExecutable mock -ComposeArguments @()
        Assert-True $current.OomKilled 'Current OOMKilled state should be accepted as evidence.'
    }
    Run-Test 'Build failures do not inspect potentially stale app containers' {
        $evidence = Get-CurrentDeploymentEvidence -Report (New-TestReport) -Phase build -DockerExecutable mock -ComposeArguments @()
        Assert-True (-not $evidence.OomKilled) 'Build phase used unrelated container state.'
    }
    Run-Test 'Explicit current failure takes priority over container warnings and OOM state' {
        function Get-CurrentDeploymentEvidence {
            return [pscustomobject]@{ OomKilled = $true; Text = 'out of memory'; ContainerExitCodes = @(137) }
        }
        $report = New-TestReport
        Report-DeploymentFailure -Report $report -Phase models -Message 'docker command failed' -ExitCode 1 -CurrentCommandOutput 'CERTIFICATE_VERIFY_FAILED self signed certificate in certificate chain'
        Assert-Equal $report.Failure.Kind 'tls' 'Container OOM evidence replaced the explicit current TLS failure.'
        Assert-Equal $script:DialogCount 0 'A TLS failure incorrectly caused a resource dialog.'
        Report-DeploymentFailure -Report $report -Phase readiness -Message 'Readiness timed out.' -ExitCode 1
        Assert-Equal $report.Failure.Kind 'memory' 'Fresh OOM evidence should explain an otherwise unconfirmed readiness failure.'
        Assert-Equal $script:DialogCount 1 'Confirmed fallback OOM should request resource guidance.'
        Report-DeploymentFailure -Report $report -Phase readiness -Message 'docker command failed' -ExitCode 1
        Assert-Equal $report.Failure.Kind 'memory' 'Fresh OOM evidence should explain an otherwise unknown current failure.'
    }
    Run-Test 'Current command errors diagnose GPU and storage even before a container exists' {
        $report = New-TestReport
        Report-DeploymentFailure -Report $report -Phase ollama -Message 'docker command failed' -ExitCode 19 -CurrentCommandOutput 'could not select device driver with capabilities: [[gpu]]'
        Assert-Equal $report.Failure.Kind 'gpu' 'GPU create failure was hidden by the generic Docker exit error.'
        Assert-Equal $report.Failure.ExitCode 19 'Native GPU failure code was changed.'
        Report-DeploymentFailure -Report $report -Phase assets -Message 'docker command failed' -ExitCode 28 -CurrentCommandOutput 'No space left on device SECRET_NATIVE_ERROR'
        Assert-Equal $report.Failure.Kind 'storage' 'Temporary asset container ENOSPC failure was lost.'
        Assert-True (-not ([IO.File]::ReadAllText($report.ReportPath)).Contains('SECRET_NATIVE_ERROR')) 'Raw native output leaked into the report.'
    }
    Run-Test 'Failed native output is bounded, preserved once, and cleared after success' {
        $project = Split-Path -Parent $PSScriptRoot
        $tokens = $null; $parseErrors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $project 'scripts/launch.ps1'), [ref]$tokens, [ref]$parseErrors)
        $definition = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-Docker' }, $true)
        . ([scriptblock]::Create($definition.Extent.Text))
        $oldExitSetting = $env:TEST_NATIVE_EXIT
        $oldOrderSetting = $env:TEST_NATIVE_ORDER
        if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
            $fake = Join-Path $script:CaseRoot 'native-test.cmd'
            $body = @'
@echo off
if "%TEST_NATIVE_ORDER%"=="first" echo could not select device driver with capabilities: [[gpu]] 1>&2
for /L %%i in (1,1,205) do echo output-line-%%i
if not "%TEST_NATIVE_ORDER%"=="first" echo could not select device driver with capabilities: [[gpu]] 1>&2
exit /b %TEST_NATIVE_EXIT%
'@
            [IO.File]::WriteAllText($fake, $body.Replace("`r`n", "`n").Replace("`n", "`r`n"), [Text.Encoding]::ASCII)
        } else {
            $fake = Join-Path $script:CaseRoot 'native-test'
            $body = @'
#!/bin/sh
if [ "$TEST_NATIVE_ORDER" = first ]; then printf 'could not select device driver with capabilities: [[gpu]]\n' >&2; fi
i=1
while [ "$i" -le 205 ]; do printf 'output-line-%s\n' "$i"; i=$((i+1)); done
if [ "$TEST_NATIVE_ORDER" != first ]; then printf 'could not select device driver with capabilities: [[gpu]]\n' >&2; fi
exit "$TEST_NATIVE_EXIT"
'@
            [IO.File]::WriteAllText($fake, $body.Replace("`r`n", "`n"))
            & /bin/chmod +x $fake
        }
        $script:Docker = $fake
        try {
            $env:TEST_NATIVE_EXIT = '19'
            # 'first' reproduces the merge race deterministically: the error line
            # precedes more than a full buffer of stdout and must still survive.
            foreach ($order in @('last', 'first')) {
                $env:TEST_NATIVE_ORDER = $order
                $caughtCode = $null
                try { Invoke-Docker test 6>$null } catch { $caughtCode = $_.Exception.Data['NativeExitCode'] }
                Assert-Equal $caughtCode 19 'Native failure code was not attached to the exception.'
                Assert-True ($script:FailedDockerOutput.Contains('[[gpu]]')) "Native stderr evidence was lost ($order)."
                Assert-True (($script:FailedDockerOutput -split '\r?\n').Count -le 200) 'Diagnostic buffer is unbounded.'
                Assert-True ($script:FailedDockerOutput.Contains('output-line-205')) 'Latest stdout was not retained.'
            }
            $env:TEST_NATIVE_EXIT = '0'
            Invoke-Docker test 6>$null
            Assert-Equal $script:FailedDockerOutput '' 'A successful command retained stale failure output.'
        } finally { $env:TEST_NATIVE_EXIT = $oldExitSetting; $env:TEST_NATIVE_ORDER = $oldOrderSetting }
    }
    Run-Test 'Dialog suppression is safe for headless or explicitly opted-out sessions' {
        . $Library
        function Add-Type { throw 'A suppressed dialog must not load Windows Forms.' }
        Show-RequirementsFailureDialog -Reason 'test' -Action 'test' -ReportPath 'test'
    }
} finally {
    $env:ALGAE_NO_DIALOG = $oldNoDialog
    Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force
}
Write-Host "`nRequirements tests: $script:Passed passed, $script:Failed failed."
if ($script:Failed -ne 0) { exit 1 }
exit 0
