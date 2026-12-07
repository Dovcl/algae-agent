param([Parameter(Mandatory = $true)][string]$ConfigurationPath)
$ErrorActionPreference = 'Stop'
try {
    . (Join-Path $PSScriptRoot 'windows-idle.ps1')
    $configuration = Get-Content -LiteralPath $ConfigurationPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($configuration.AppId -cnotmatch '^[a-f0-9]{64}$' -or $configuration.OllamaId -cnotmatch '^[a-f0-9]{64}$' -or
        $configuration.Instance -cnotmatch '^[a-f0-9]{32}$' -or -not $configuration.Project -or
        -not $configuration.AppStartedAt -or -not $configuration.OllamaStartedAt -or
        [int]$configuration.PollSeconds -lt 1 -or [int]$configuration.PollSeconds -gt 60) {
        throw 'Invalid idle-monitor configuration.'
    }
    [IO.File]::WriteAllText(($ConfigurationPath + '.ready'), [string]$PID)
    while ($true) {
        $result = Invoke-IdleWatchCycle -Configuration $configuration
        if ($result -in @('stopped', 'stale', 'disabled')) { exit 0 }
        Start-Sleep -Seconds $configuration.PollSeconds
    }
} catch {
    Write-Error $_
    exit 1
} finally {
    if (Test-Path -LiteralPath ($ConfigurationPath + '.ready')) { Remove-Item -LiteralPath ($ConfigurationPath + '.ready') -Force }
}
