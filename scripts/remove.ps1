$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'windows-idle.ps1')
function Invoke-RemoveDocker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker 명령에 실패했습니다. 종료 코드 $LASTEXITCODE" }
}
function Assert-RemoveContainerOwners([string]$project, [string]$root) {
    foreach ($container in @(Invoke-RemoveDocker ps -aq --filter "label=com.docker.compose.project=$project")) {
        $item = (Invoke-RemoveDocker inspect $container | Out-String | ConvertFrom-Json)
        $owner = $item[0].Config.Labels.'com.docker.compose.project.working_dir'
        if (-not $owner -or [IO.Path]::GetFullPath($owner) -ne $root) {
            throw "같은 프로젝트가 다른 설치 폴더에 연결되어 있습니다. 해당 폴더에서 제거하세요: $owner"
        }
    }
}
$lock = Enter-IdleLifecycleLock -Root $root -WaitMilliseconds 30000
if ($null -eq $lock) { throw '다른 시작·종료 작업이 끝난 뒤 다시 시도하세요.' }
try {
    $compose = @('compose', '--project-directory', $root)
    if (Test-Path -LiteralPath (Join-Path $root '.env')) { $compose += @('--env-file', (Join-Path $root '.env')) }
    $compose += @('-f', (Join-Path $root 'compose.yaml'))
    $project = (Invoke-RemoveDocker @compose config --format json | Out-String | ConvertFrom-Json).name
    if ($project -notmatch '^[a-z0-9][a-z0-9_-]*$') { throw 'Compose 프로젝트를 확인할 수 없습니다.' }
    Assert-RemoveContainerOwners $project $root
    $volumes = @(foreach ($role in 'ollama-models','agent-logs') {
        Invoke-RemoveDocker volume ls -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.volume=$role" |
            Where-Object { $_ -ceq "${project}_${role}" }
    })
    Write-Host "프로젝트 $project · 설치 폴더 $root"
    Invoke-RemoveDocker @compose ps -a
    $usage = @(docker system df -v)
    foreach ($volume in $volumes) {
        $match = $usage | Where-Object { $_ -match ('^' + [regex]::Escape($volume) + '\s+\d+\s+(\S+)\s*$') } | Select-Object -First 1
        $size = if ($match) { ($match -split '\s+')[-1] } else { '확인 불가' }
        Write-Host "대상 볼륨 $volume · 현재 사용량 $size"
    }
    Write-Host '1 앱 컨테이너 제거 · 모델과 로그 보존'
    Write-Host '2 앱 컨테이너와 위의 모델·로그 볼륨 제거 (동일 프로젝트 이름의 설치본에서 공유)'
    Write-Host '설치 폴더·브라우저 기록·Docker 자체는 별도로 관리합니다. Enter로 취소합니다.'
    $choice = Read-Host '선택 (1/2)'
    if ($choice -notin '1','2') { Write-Host '취소했습니다.'; return }
    if ($choice -eq '2' -and (Read-Host '모델·로그 삭제를 확인하려면 프로젝트 이름을 입력하세요') -cne $project) {
        Write-Host '취소했습니다.'; return
    }
    Assert-RemoveContainerOwners $project $root
    Invoke-RemoveDocker @compose down
    if ($choice -eq '2') {
        foreach ($volume in $volumes) { Invoke-RemoveDocker volume rm $volume }
    }
    Write-Host '제거가 완료되었습니다. 설치 폴더·화면 기록 정리 방법은 docs/사용자_매뉴얼.md에 있습니다.'
} finally { Exit-IdleLifecycleLock -Lock $lock }
