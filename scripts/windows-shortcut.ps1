# Desktop shortcut to START.bat with the deployment icon (assets/algae-agent.ico).
# Best effort: a failure prints a warning and never blocks startup. A shortcut
# the user deleted is not recreated; DESKTOP_SHORTCUT=0 in .env disables it.
# This file contains Korean text: keep it UTF-8 with BOM for Windows PowerShell 5.1.

$script:AlgaeShortcutFileName = '조류 관리 Agent.lnk'
$script:AlgaeShortcutDescription = '조류 관리 LLM Agent 시작'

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
            Write-Host "`n[Algae Agent] Desktop folder was not found; skipped the desktop shortcut." -ForegroundColor Yellow
            return 'no-desktop'
        }
        $link = Join-Path $desktop $script:AlgaeShortcutFileName
        $marker = Join-Path (Join-Path $Root '.runtime') 'desktop-shortcut.txt'
        $existing = Test-Path -LiteralPath $link
        # Created on this Desktop before and gone now: the user removed it.
        if (-not $existing -and (Test-Path -LiteralPath $marker -PathType Leaf) -and
            [IO.File]::ReadAllText($marker).Trim() -eq $link) {
            return 'removed-by-user'
        }
        $icon = Join-Path (Join-Path $Root 'assets') 'algae-agent.ico'
        if (-not (Test-Path -LiteralPath $icon -PathType Leaf)) { $icon = '' }
        # Rewritten on every START so a moved deployment folder stays reachable.
        Save-AlgaeShortcut -Path $link -Target (Join-Path $Root 'START.bat') -WorkingDirectory $Root -Icon $icon
        [void](New-Item -ItemType Directory -Path (Split-Path -Parent $marker) -Force)
        [IO.File]::WriteAllText($marker, $link)
        if ($existing) { return 'updated' }
        Write-Host "`n[Algae Agent] Desktop shortcut created: $link" -ForegroundColor Cyan
        return 'created'
    } catch {
        Write-Host "`n[Algae Agent] Desktop shortcut was not created: $($_.Exception.Message)" -ForegroundColor Yellow
        return 'failed'
    }
}
