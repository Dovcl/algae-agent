# Elevated helper; only WSL/Windows prerequisites run with administrator rights.
$ErrorActionPreference = 'Stop'
try {
    . (Join-Path $PSScriptRoot 'windows-wsl.ps1')
    $code = Install-WslPrerequisites
    if ($code -eq 3010) {
        Write-Host '[Algae Agent] Restart Windows, then run START.bat or START.exe again.' -ForegroundColor Yellow
    }
    exit $code
} catch {
    Write-Host ("`n[WSL ERROR] " + $_.Exception.Message) -ForegroundColor Red
    # Keep the elevated error readable; the parent also receives failure.
    [void](Read-Host 'Press Enter to close this setup window')
    exit 1
}
