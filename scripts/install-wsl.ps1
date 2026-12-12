# Elevated helper; only WSL/Windows prerequisites run with administrator rights.
$ErrorActionPreference = 'Stop'
try {
    . (Join-Path $PSScriptRoot 'windows-wsl.ps1')
    $code = Install-WslPrerequisites
    if ($code -eq 3010) {
        Write-Host '[ALGENT] Windows를 다시 시작한 뒤 START.bat 또는 ALGENT.exe를 실행하세요.' -ForegroundColor Yellow
    }
    exit $code
} catch {
    Write-Host ("`n[WSL 오류] " + $_.Exception.Message) -ForegroundColor Red
    # Keep the elevated error readable; the parent also receives failure.
    [void](Read-Host 'Press Enter to close this setup window')
    exit 1
}
