# Runs the Windows launcher tests in order, as the workflow did before, and
# keeps their combined output. On the first failure the end of that output
# becomes public error annotations (annotate_failure.py), because job logs
# need a signed-in GitHub account. Keep this file ASCII for PowerShell 5.1.
param([Parameter(Mandatory = $true)][string]$Label)

$log = Join-Path $env:RUNNER_TEMP ('windows-tests-ps{0}.log' -f $PSVersionTable.PSVersion.Major)
$tests = 'test_windows_wsl', 'test_windows_certificates', 'test_windows_idle', 'test_windows_requirements', 'test_windows_shortcut'
foreach ($test in $tests) {
    "=== $Label $test" | Tee-Object -FilePath $log -Append
    $global:LASTEXITCODE = 0
    $code = 0
    try {
        & ".\tests\$test.ps1" *>&1 | Tee-Object -FilePath $log -Append
        $code = $global:LASTEXITCODE
    } catch {
        ($_ | Out-String) | Tee-Object -FilePath $log -Append
        $code = 1
    }
    if ($code -ne 0) {
        python (Join-Path $PSScriptRoot 'annotate_failure.py') $log "$Label $test"
        exit $code
    }
}
exit 0
