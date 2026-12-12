#!/usr/bin/env bash
# Remove only this Compose project's runtime. Local user files stay on disk.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$root/scripts/lifecycle.sh"
trap release_lifecycle_lock EXIT
acquire_lifecycle_lock "$root" wait
compose=(docker compose --project-directory "$root")
if [ -f "$root/.env" ]; then compose+=(--env-file "$root/.env"); fi
compose+=(-f "$root/compose.yaml")
project="$("${compose[@]}" config | sed -n 's/^name: //p')"
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || { echo 'Compose 프로젝트를 확인할 수 없습니다.' >&2; exit 1; }
check_owners() {
  local containers container owner
  containers="$(docker ps -aq --filter "label=com.docker.compose.project=$project")" || return 1
  for container in $containers; do
    owner="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$container")" || return 1
    if [ "$owner" != "$root" ]; then
      echo "다른 폴더에서 실행한 $project 컨테이너가 있습니다. 해당 폴더에서 제거하세요: $owner" >&2
      return 1
    fi
  done
}
check_owners
volumes=()
for role in ollama-models agent-logs; do
  found="$(docker volume ls -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.volume=$role")"
  for volume in $found; do
    if [ "$volume" = "${project}_${role}" ]; then volumes+=("$volume"); fi
  done
done
printf '프로젝트 %s · 설치 폴더 %s\n' "$project" "$root"
"${compose[@]}" ps -a
usage="$(docker system df -v 2>/dev/null || true)"
for volume in ${volumes[@]+"${volumes[@]}"}; do
  size="$(awk -v name="$volume" '$1 == name && NF == 3 {print $3}' <<<"$usage")"
  printf '대상 볼륨 %s · 현재 사용량 %s\n' "$volume" "${size:-확인 불가}"
done
echo '1 앱 컨테이너 제거 · 모델과 로그 보존'
echo '2 앱 컨테이너와 위의 모델·로그 볼륨 제거 (동일 프로젝트 이름의 설치본에서 공유)'
echo '설치 폴더·브라우저 기록·Docker 자체는 별도로 관리합니다. Enter로 취소합니다.'
read -r -p '선택 (1/2): ' choice || exit 0
case "$choice" in
  1) check_owners; "${compose[@]}" down ;;
  2)
    read -r -p '위 모델과 로그 삭제를 확인하려면 프로젝트 이름을 입력하세요: ' confirmation || exit 0
    [ "$confirmation" = "$project" ] || { echo '취소했습니다.'; exit 0; }
    check_owners
    "${compose[@]}" down
    for volume in ${volumes[@]+"${volumes[@]}"}; do docker volume rm "$volume"; done ;;
  *) echo '취소했습니다.'; exit 0 ;;
esac
echo '제거가 완료되었습니다. 설치 폴더·화면 기록 정리 방법은 docs/사용자_매뉴얼.md에 있습니다.'
