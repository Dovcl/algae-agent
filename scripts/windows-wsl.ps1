# Windows PowerShell 5.1 compatible. Dot-sourcing defines functions only.
# WSL package installation does not require installing a user Linux distribution.
$script:WslMinimumVersion = [version]'2.1.5'

function Get-WslExecutable {
    $system = Join-Path $env:WINDIR 'System32'
    if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) {
        $system = Join-Path $env:WINDIR 'Sysnative'
    }
    $executable = Join-Path $system 'wsl.exe'
    if (Test-Path -LiteralPath $executable) { return $executable }
    return $null
}

function Invoke-WslProbe([string]$Executable, [string[]]$Arguments) {
    # A missing-WSL stub can prompt for installation. Close stdin and bound the
    # read-only probe so START never hangs waiting for a hidden key press.
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Executable
    $info.Arguments = $Arguments -join ' '
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $info
    try {
        [void]$process.Start()
        $process.StandardInput.Close()
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(30000)) {
            $process.Kill()
            [void]$process.WaitForExit(5000)
            return [pscustomobject]@{ ExitCode = -1; Output = 'WSL probe timed out.' }
        }
        # WSL output can contain UTF-16 NULs when read through a redirected pipe.
        $output = ($stdout.GetAwaiter().GetResult() + $stderr.GetAwaiter().GetResult()).Replace([string][char]0, '')
        return [pscustomobject]@{ ExitCode = $process.ExitCode; Output = $output }
    } finally { $process.Dispose() }
}

function Test-WslVirtualMachinePlatform {
    try {
        # Unlike Get-WindowsOptionalFeature, this read-only query can run from
        # the ordinary user's launcher without opening an administrator window.
        $feature = Get-CimInstance -ClassName Win32_OptionalFeature -Filter "Name='VirtualMachinePlatform'" -ErrorAction Stop
        if ($feature.InstallState -eq 1) { return $true }
        if ($feature.InstallState -in @(2, 3)) { return $false }
    } catch {
        # Some managed PCs restrict WMI queries; retain the native status probe.
    }
    return $null
}

function Get-WslState {
    $executable = Get-WslExecutable
    if (-not $executable) {
        return [pscustomobject]@{ Path = $null; Version = $null; Ready = $false; VersionExitCode = -1; StatusExitCode = -1 }
    }
    $package = Invoke-WslProbe -Executable $executable -Arguments @('--version')
    $status = Invoke-WslProbe -Executable $executable -Arguments @('--status')
    $platform = Test-WslVirtualMachinePlatform
    $version = $null
    $text = $package.Output.Replace([string][char]0, '')
    # Match the WSL package line, never the later kernel/Windows/WSLg versions.
    if ($package.ExitCode -eq 0 -and $text -match '(?im)^\s*WSL[^\r\n0-9]*([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)') {
        $version = [version]$Matches[1]
    }
    return [pscustomobject]@{
        Path = $executable
        Version = $version
        Ready = ($null -ne $version -and $version -ge $script:WslMinimumVersion -and $status.ExitCode -eq 0 -and $platform -ne $false)
        PlatformEnabled = $platform
        VersionExitCode = $package.ExitCode
        StatusExitCode = $status.ExitCode
    }
}

function Get-WslBootId {
    try {
        $boot = (Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime
        return $boot.ToUniversalTime().Ticks.ToString()
    } catch { return '' }
}

function Test-WslAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-WslElevatedInstaller([string]$InstallerPath) {
    $system = Join-Path $env:WINDIR 'System32'
    if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) {
        $system = Join-Path $env:WINDIR 'Sysnative'
    }
    $powershell = Join-Path $system 'WindowsPowerShell\v1.0\powershell.exe'
    # Windows file names cannot contain a double quote. No user input is run as code.
    $parameters = @{
        FilePath = $powershell
        ArgumentList = ('-NoLogo -NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $InstallerPath)
        WorkingDirectory = (Split-Path -Parent $InstallerPath)
        Wait = $true
        PassThru = $true
    }
    if (-not (Test-WslAdministrator)) { $parameters.Verb = 'RunAs' }
    try {
        $process = Start-Process @parameters
        return [int]$process.ExitCode
    } catch {
        throw ('WSL 관리자 설정을 시작하지 못했거나 취소했습니다. 시작 파일을 다시 실행해 Windows UAC 승인을 확인하세요. ' + $_.Exception.Message)
    }
}

function Get-WslFeatureState([string]$Name) {
    return (Get-WindowsOptionalFeature -Online -FeatureName $Name -ErrorAction Stop).State.ToString()
}

function Enable-WslFeature([string]$Name) {
    $result = Enable-WindowsOptionalFeature -Online -FeatureName $Name -All -NoRestart -ErrorAction Stop
    return [bool]$result.RestartNeeded
}

function Invoke-WslSetupCommand([string]$Executable, [string[]]$Arguments) {
    Write-Host ('[ALGENT] wsl ' + ($Arguments -join ' ')) -ForegroundColor Cyan
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -NoNewWindow -Wait -PassThru
    return [int]$process.ExitCode
}

function Install-WslPrerequisites {
    if (-not (Test-WslAdministrator)) { throw 'WSL 설정에 관리자 권한이 필요합니다.' }
    $restart = $false
    $feature = Get-WslFeatureState -Name 'VirtualMachinePlatform'
    if ($feature -like '*Pending') {
        return 3010
    }
    if ($feature -ne 'Enabled') {
        Write-Host '[ALGENT] WSL 2를 위한 가상 머신 플랫폼을 활성화합니다.' -ForegroundColor Cyan
        $restart = Enable-WslFeature -Name 'VirtualMachinePlatform'
    }
    $executable = Get-WslExecutable
    if (-not $executable) {
        # Some older Windows images do not expose the WSL command until the
        # inbox component is enabled. Modern WSL 2 does not otherwise need WSL 1.
        $legacy = Get-WslFeatureState -Name 'Microsoft-Windows-Subsystem-Linux'
        if ($legacy -like '*Pending') { return 3010 }
        if ($legacy -ne 'Enabled') {
            $legacyRestart = Enable-WslFeature -Name 'Microsoft-Windows-Subsystem-Linux'
            $restart = $restart -or $legacyRestart
        }
        $executable = Get-WslExecutable
        if (-not $executable) {
            if ($restart) { return 3010 }
            throw 'Windows 기능을 켠 뒤에도 wsl.exe가 없습니다. Windows 업데이트와 https://learn.microsoft.com/ko-kr/windows/wsl/install 을 확인하세요.'
        }
    }
    $state = Get-WslState
    if ($state.Ready) {
        if ($restart) { return 3010 }
        return 0
    }
    if ($null -ne $state.Version -or $state.StatusExitCode -eq 0) {
        # Includes legacy inbox WSL, which does not implement --version.
        $arguments = @('--update')
    } else {
        $arguments = @('--install', '--no-distribution')
    }
    $code = Invoke-WslSetupCommand -Executable $executable -Arguments $arguments
    if ($code -eq 3010 -or $code -eq 1641) { return 3010 }
    if ($code -ne 0) {
        throw "WSL 설치에 실패했습니다 (종료 $code). 설치 로그·네트워크·Windows 업데이트 설정을 확인하고 다시 시작하세요."
    }
    if ($restart) { return 3010 }
    if (-not (Get-WslState).Ready) {
        throw 'WSL 2가 아직 준비되지 않았습니다. Windows 재시작 후 시작 파일을 다시 실행하세요. 계속 실패하면 wsl --status, BIOS/UEFI 가상화와 Windows 업데이트를 확인하세요.'
    }
    return 0
}

function Ensure-WSL([string]$Root) {
    $marker = Join-Path $Root '.runtime\wsl-restart.json'
    $bootId = Get-WslBootId
    if (Test-Path -LiteralPath $marker) {
        $pending = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
        if ($bootId -and $pending.boot_id -eq $bootId) {
            Write-Host '[ALGENT] WSL 설치를 마치려면 Windows를 재시작하세요.' -ForegroundColor Yellow
            return 3010
        }
        Remove-Item -LiteralPath $marker
    }
    $state = Get-WslState
    if ($state.Ready) {
        Write-Host "[ALGENT] WSL $($state.Version) 준비 완료." -ForegroundColor Cyan
        return 0
    }
    Write-Host '[ALGENT] Docker 실행에 필요한 WSL 2를 준비합니다. Windows 관리자 승인 창을 확인하세요.' -ForegroundColor Cyan
    $installer = Join-Path $Root 'scripts\install-wsl.ps1'
    $code = Invoke-WslElevatedInstaller -InstallerPath $installer
    if ($code -eq 3010 -or $code -eq 1641) {
        if ($bootId) {
            [void](New-Item -ItemType Directory -Path (Split-Path -Parent $marker) -Force)
            @{ boot_id = $bootId; created_at = (Get-Date).ToUniversalTime().ToString('o') } |
                ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
        }
        return 3010
    }
    if ($code -ne 0) { throw "WSL 자동 설정 실패 (종료 $code). 설치기의 오류를 확인하고 시작 파일을 다시 실행하세요." }
    if (-not (Get-WslState).Ready) {
        throw '설치 후 WSL 2가 준비되지 않았습니다. Windows 재시작 후 다시 실행하세요. 계속 실패하면 BIOS/UEFI 가상화를 확인하세요.'
    }
    Write-Host '[ALGENT] WSL 2가 준비되었습니다. Docker 확인을 시작합니다.' -ForegroundColor Cyan
    return 0
}
