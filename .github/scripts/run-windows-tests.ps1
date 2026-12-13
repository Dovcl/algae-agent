# Runs the Windows launcher tests in order, each in a new process of the same
# PowerShell, started the way START.bat starts the launcher. The workflow
# captures the output and turns a failure into public annotations, because
# job logs need a signed-in GitHub account. Keep this file ASCII for 5.1.
param([Parameter(Mandatory = $true)][string]$Label)

$exe = (Get-Process -Id $PID).Path
Write-Output ("=== {0}: PowerShell {1} ({2})" -f $Label, $PSVersionTable.PSVersion, $exe)
$tests = 'test_windows_wsl', 'test_windows_certificates', 'test_windows_idle', 'test_windows_requirements', 'test_windows_shortcut'
foreach ($test in $tests) {
    Write-Output "=== $test"
    & $exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ".\tests\$test.ps1"
    if ($LASTEXITCODE -ne 0) {
        Write-Output "=== $test exited with code $LASTEXITCODE"
        exit $LASTEXITCODE
    }
}
exit 0
