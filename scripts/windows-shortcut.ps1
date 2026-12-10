# Desktop shortcut to ALGENT with the deployment icon (assets/ALGENT.ico).
# Best effort: a failure prints a warning and never blocks startup. A shortcut
# the user deleted is not recreated; DESKTOP_SHORTCUT=0 in .env disables it.
# This file contains Korean text: keep it UTF-8 with BOM for Windows PowerShell 5.1.

$script:AlgaeShortcutFileName = 'ALGENT.lnk'
$script:AlgaeShortcutDescription = 'ALGENT 시작'

function Get-AlgaeDesktopDirectory { return [Environment]::GetFolderPath('Desktop') }

function Save-AlgaeShortcut([string]$Path, [string]$Target, [string]$WorkingDirectory, [string]$Icon) {
    $shell = New-Object -ComObject WScript.Shell
    try {
        $link = $shell.CreateShortcut($Path)
        $link.TargetPath = $Target
        $link.WorkingDirectory = $WorkingDirectory
        $link.Description = $script:AlgaeShortcutDescription
        if ($Icon) { $link.IconLocation = "$Icon,0" }
        $link.Save()
    } finally {
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
}

function Sync-DesktopShortcut([string]$Root, [string]$Setting = '1') {
    if ($Setting -eq '0') { return 'disabled' }
    try {
        $desktop = Get-AlgaeDesktopDirectory
        if ([string]::IsNullOrWhiteSpace($desktop) -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
            Write-Host "`n[ALGENT] Desktop folder was not found; skipped the desktop shortcut." -ForegroundColor Yellow
            return 'no-desktop'
        }
        $link = Join-Path $desktop $script:AlgaeShortcutFileName
        $marker = Join-Path (Join-Path $Root '.runtime') 'desktop-shortcut.txt'
        $existing = Test-Path -LiteralPath $link
        $previous = if (Test-Path -LiteralPath $marker -PathType Leaf) { [IO.File]::ReadAllText($marker).Trim() }
        $legacyLink = Join-Path $desktop '조류 관리 Agent.lnk'
        if (-not $existing) {
            if ($previous -eq $legacyLink -and (Test-Path -LiteralPath $legacyLink -PathType Leaf)) {
                Move-Item -LiteralPath $legacyLink -Destination $link
                $existing = $true
            } elseif ($previous -eq $link -or $previous -eq $legacyLink) {
                return 'removed-by-user'
            }
        }
        $icon = Join-Path (Join-Path $Root 'assets') 'ALGENT.ico'
        if (-not (Test-Path -LiteralPath $icon -PathType Leaf)) { $icon = '' }
        # Rewritten on every START so a moved deployment folder stays reachable.
        $target = Join-Path $Root 'ALGENT.exe'
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { $target = Join-Path $Root 'START.bat' }
        Save-AlgaeShortcut -Path $link -Target $target -WorkingDirectory $Root -Icon $icon
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent $marker) -Force)
        [IO.File]::WriteAllText($marker, $link)
        if ($existing) { return 'updated' }
        Write-Host "`n[ALGENT] Desktop shortcut created: $link" -ForegroundColor Cyan
        return 'created'
    } catch {
        Write-Host "`n[ALGENT] Desktop shortcut was not created: $($_.Exception.Message)" -ForegroundColor Yellow
        return 'failed'
    }
}
