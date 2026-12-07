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
        throw ('WSL administrator setup could not start or was canceled. Approve the Windows UAC prompt when running START again. ' + $_.Exception.Message)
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
    Write-Host ('[Algae Agent] wsl ' + ($Arguments -join ' ')) -ForegroundColor Cyan
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -NoNewWindow -Wait -PassThru
    return [int]$process.ExitCode
}

function Install-WslPrerequisites {
    if (-not (Test-WslAdministrator)) { throw 'WSL setup requires administrator access.' }
    $restart = $false
    $feature = Get-WslFeatureState -Name 'VirtualMachinePlatform'
    if ($feature -like '*Pending') {
        return 3010
    }
    if ($feature -ne 'Enabled') {
        Write-Host '[Algae Agent] Enabling Virtual Machine Platform for WSL 2.' -ForegroundColor Cyan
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
            throw 'wsl.exe is unavailable after enabling Windows features. Install Windows updates and check https://learn.microsoft.com/en-us/windows/wsl/install.'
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
        throw "WSL setup failed (exit $code). Check the installer output and network/Windows Update settings, then run START again."
    }
    if ($restart) { return 3010 }
    if (-not (Get-WslState).Ready) {
        throw 'WSL setup finished but WSL 2 is not ready. Restart Windows and run START again. If it still fails, check hardware virtualization in BIOS/UEFI and Windows updates. Run wsl --status for details.'
    }
    return 0
}

function Ensure-WSL([string]$Root) {
    $marker = Join-Path $Root '.runtime\wsl-restart.json'
    $bootId = Get-WslBootId
    if (Test-Path -LiteralPath $marker) {
        $pending = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
        if ($bootId -and $pending.boot_id -eq $bootId) {
            Write-Host '[Algae Agent] WSL setup is waiting for a Windows restart; installation will not be repeated in this boot.' -ForegroundColor Yellow
            return 3010
        }
        Remove-Item -LiteralPath $marker
    }
    $state = Get-WslState
    if ($state.Ready) {
        Write-Host "[Algae Agent] WSL $($state.Version) is ready." -ForegroundColor Cyan
        return 0
    }
    Write-Host '[Algae Agent] Preparing WSL 2 before Docker. Approve the Windows administrator prompt. No Ubuntu distribution will be installed.' -ForegroundColor Cyan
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
    if ($code -ne 0) { throw "WSL automatic setup failed (exit $code). Docker has not been started. Run START again after resolving the installer message." }
    if (-not (Get-WslState).Ready) {
        throw 'WSL installer returned success, but WSL 2 is not ready. Restart Windows and run START again; check BIOS/UEFI virtualization if the problem remains.'
    }
    Write-Host '[Algae Agent] WSL 2 is ready. Continuing with Docker.' -ForegroundColor Cyan
    return 0
}
