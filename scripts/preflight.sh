#!/usr/bin/env bash
# Called during START, after Docker is available and before any application pull.
preflight_setting() {
  local value
  value="$(read_setting "$1" "$2")"
  case "$value" in ''|*[!0-9]*) return 1 ;; esac
  [ "${#value}" -le 4 ] && [ "$value" -ge 1 ] || return 1
  printf '%d' "$((10#$value))"
}

validate_engine_settings() {
  local key value maximum default
  for key in ALGENT_NUM_CTX ALGENT_QUERY_TIMEOUT_SECONDS ALGENT_LLM_CALL_TIMEOUT_SECONDS ALGENT_CPU_THREADS ALGENT_WARMUP; do
    case "$key" in
      ALGENT_NUM_CTX) default=32768 ;;
      ALGENT_QUERY_TIMEOUT_SECONDS) default=420 ;;
      ALGENT_LLM_CALL_TIMEOUT_SECONDS) default=180 ;;
      *) default=auto ;;
    esac
    value="$(read_setting "$key" "$default")"
    case "$key" in
      ALGENT_NUM_CTX)
        case "$value" in 16384|32768) ;; *) die 'ALGENT_NUM_CTX에는 16384 또는 32768을 입력하세요.' ;; esac ;;
      ALGENT_WARMUP)
        case "$value" in auto|0|1) ;; *) die 'ALGENT_WARMUP에는 auto, 0, 1 중 하나를 입력하세요.' ;; esac ;;
      *)
        maximum=7200
        if [ "$key" = ALGENT_CPU_THREADS ]; then
          if [ "$value" = auto ]; then export "$key=auto"; continue; fi
          maximum=1024
        fi
        case "$value" in ''|*[!0-9]*) die "$key 값은 1~$maximum 사이의 정수여야 합니다." ;; esac
        [ "${#value}" -le 4 ] && [ "$((10#$value))" -ge 1 ] && [ "$((10#$value))" -le "$maximum" ] || die "$key 값은 1~$maximum 사이의 정수여야 합니다." ;;
    esac
    export "$key=$value"
  done
}

choose_accelerator() {
  ACCELERATOR=cpu
  [ "$REQUESTED_ACCELERATOR" != cpu ] || return 0
  local reason='' vram='' resident='' ids='' project="${COMPOSE_PROJECT_NAME:-$(read_setting COMPOSE_PROJECT_NAME algae-agent)}"
  if [ "$OS" = Darwin ]; then
    reason='현재 macOS Docker 배포는 CPU를 사용합니다.'
  elif ! command -v nvidia-smi >/dev/null 2>&1; then reason='NVIDIA 드라이버 또는 nvidia-smi를 찾을 수 없습니다.'
  else
    vram="$(nvidia-smi -i "$NVIDIA_DEVICE_ID" --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | awk 'NR==1 && $1~/^[0-9]+$/ {print $1}' || true)"
    if ! requirements_number "$vram"; then reason='선택한 NVIDIA 장치의 남은 VRAM을 확인하지 못했습니다.'
    elif [ "$vram" -lt "$((GPU_VRAM_MIN * 1024))" ]; then
      # Account for the model already resident on our selected GPU on repeat START.
      ids="$("${DOCKER[@]}" ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=ollama 2>/dev/null || true)"
      if [ -n "$ids" ] && [ "$("${DOCKER[@]}" inspect --format '{{range .HostConfig.DeviceRequests}}{{range .DeviceIDs}}{{println .}}{{end}}{{end}}' "$ids" 2>/dev/null || true)" = "$NVIDIA_DEVICE_ID" ]; then
        resident="$("${DOCKER[@]}" exec "$ids" ollama ps 2>/dev/null || true)"
      fi
      if ! printf '%s\n' "$resident" | awk '/exaone3[.]5:7[.]8b/ && /GPU/ {found=1} END {exit !found}'; then
        reason="선택한 장치의 남은 VRAM은 ${vram}MiB입니다 (정책 ${GPU_VRAM_MIN}GiB)."
      fi
    fi
  fi
  if [ -z "$reason" ]; then ACCELERATOR=nvidia; return 0; fi
  [ "$REQUESTED_ACCELERATOR" != nvidia ] || die "$reason 드라이버·장치 번호를 확인하거나 .env에서 ACCELERATOR=cpu를 선택하세요."
  say "$reason CPU 모드의 자원을 검사합니다."
}

select_cpu_archive() {
  local manifest="$ROOT/config/cpu-image.sha256" existing arch
  CPU_ARCHIVE_IMPORT=''
  [ -f "$manifest" ] || return 0
  IFS=' ' read -r CPU_ARCHIVE_SHA CPU_ARCHIVE_NAME < "$manifest"
  IFS=' ' read -r CPU_IMAGE_ID CPU_IMAGE_TAG < <(sed -n '2p' "$manifest")
  [[ "$CPU_ARCHIVE_SHA" =~ ^[a-f0-9]{64}$ && "$CPU_IMAGE_ID" =~ ^[a-f0-9]{64}$ && "$CPU_ARCHIVE_NAME" = ALGENT-ollama-cpu-linux-amd64.tar.gz && "$CPU_IMAGE_TAG" = algent/ollama-cpu:0.40.7-amd64 ]] || die 'CPU 이미지 배포 정보가 올바르지 않습니다. 전체 ZIP을 다시 확인하세요.'
  local archive_file="$ROOT/$CPU_ARCHIVE_NAME"
  if [ ! -f "$archive_file" ] && [ -f "$ROOT/dist/$CPU_ARCHIVE_NAME" ]; then archive_file="$ROOT/dist/$CPU_ARCHIVE_NAME"; fi
  existing="$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$CPU_IMAGE_TAG" 2>/dev/null || true)"
  if [ ! -f "$archive_file" ] && [ "$existing" != "sha256:$CPU_IMAGE_ID" ]; then return 0; fi
  arch="$("${DOCKER[@]}" info --format '{{.OSType}}/{{.Architecture}}' 2>/dev/null || true)"
  case "$arch" in linux/amd64|linux/x86_64) ;; *) say '로컬 경량 이미지는 Linux amd64 전용입니다. 현재 Docker 플랫폼의 기본 이미지를 사용합니다.'; return 0 ;; esac
  if [ -n "$existing" ] && [ "$existing" != "sha256:$CPU_IMAGE_ID" ]; then die '같은 이름의 다른 CPU 이미지가 있습니다. 로컬 태그와 배포 버전을 확인하세요.'; fi
  OLLAMA_IMAGE="$CPU_IMAGE_TAG"
  if [ -z "$existing" ]; then CPU_ARCHIVE_IMPORT="$archive_file"; fi
}

load_cpu_archive() {
  [ -n "${CPU_ARCHIVE_IMPORT:-}" ] || return 0
  local checksum
  if command -v sha256sum >/dev/null 2>&1; then checksum="$(sha256sum "$CPU_ARCHIVE_IMPORT" | awk '{print $1}')"
  else checksum="$(shasum -a 256 "$CPU_ARCHIVE_IMPORT" | awk '{print $1}')"; fi
  [ "$checksum" = "$CPU_ARCHIVE_SHA" ] || die 'CPU 이미지 파일의 SHA-256이 배포본과 다릅니다. 같은 릴리스의 파일을 다시 받으세요.'
  say '검증한 CPU 경량 이미지를 Docker에 등록합니다.'
  "${DOCKER[@]}" load --input "$CPU_ARCHIVE_IMPORT"
  [ "$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$CPU_IMAGE_TAG")" = "sha256:$CPU_IMAGE_ID" ] || die '등록된 CPU 이미지의 식별 해시가 배포본과 다릅니다.'
  CPU_ARCHIVE_IMPORT=''
}

set_ollama_image() {
  CPU_ARCHIVE_IMPORT=''
  OLLAMA_IMAGE="$(read_setting OLLAMA_IMAGE ollama/ollama:0.40.7)"
  if [ "$ACCELERATOR" = cpu ]; then
    local cpu_image
    cpu_image="$(read_setting DEPLOY_CPU_IMAGE '')"
    if [ -n "$cpu_image" ]; then OLLAMA_IMAGE="$cpu_image"
    elif [ "$OLLAMA_IMAGE" = ollama/ollama:0.40.7 ]; then select_cpu_archive; fi
  fi
  ALGENT_GPU_NAME=''
  if [ "$ACCELERATOR" = nvidia ]; then
    ALGENT_GPU_NAME="$(nvidia-smi -i "$NVIDIA_DEVICE_ID" --query-gpu=name --format=csv,noheader 2>/dev/null | head -n 1 || true)"
  fi
  export ACCELERATOR NVIDIA_DEVICE_ID OLLAMA_IMAGE ALGENT_GPU_NAME
}

preflight_fail() {
  [ "$SKIP_PREFLIGHT" != 1 ] || { say "[사용자 설정] $*"; return 0; }
  die "$* 설정을 확인하고 다시 시작하세요. 측정 예외를 직접 허용하려면 .env에서 DEPLOY_SKIP_PREFLIGHT=1을 선택하세요."
}

configured_limits() {
  local files=(-f "$ROOT/compose.yaml")
  if [ "$ACCELERATOR" = nvidia ]; then files+=(-f "$ROOT/compose.gpu.yaml"); fi
  # Only emit effective limits. Compose's full interpolated config can include
  # user-specific environment settings and should never enter the startup log.
  "${DOCKER[@]}" compose --project-directory "$ROOT" --env-file "$ROOT/.env" "${files[@]}" config --format yaml | awk '
    /^services:$/ {services=1; next}
    /^[^ ]/ {services=0}
    services && /^  [^ ]/ {svc=$1; sub(/:$/, "", svc); next}
    services && /^    [^ ]/ {deploy=($1=="deploy:"); resources=0; limits=0}
    services && /^      [^ ]/ {resources=deploy && ($1=="resources:"); limits=0}
    services && /^        [^ ]/ {limits=resources && ($1=="limits:")}
    services && (svc=="app" || svc=="ollama") && (/^    mem_limit:/ || (limits && /^          memory:/)) {print svc "=" $2}
  '
}

check_capacity() {
  local min="$CPU_RAM_MIN" probe_output code=0 cached=0 volume arg
  local project="${COMPOSE_PROJECT_NAME:-$(read_setting COMPOSE_PROJECT_NAME algae-agent)}"
  [ "$ACCELERATOR" != nvidia ] || min="$GPU_RAM_MIN"
  if ! requirements_number "${DOCKER_RAM_BYTES:-}"; then
    preflight_fail 'Docker 메모리 한도를 읽지 못해 다운로드를 보류했습니다.'
  elif [ "$DOCKER_RAM_BYTES" -lt "$((min * 1073741824))" ]; then
    preflight_fail "$ACCELERATOR 모드의 Docker 할당 메모리 $(requirements_gib "$DOCKER_RAM_BYTES")가 배포 정책 ${min}GiB에 미달합니다. WSL 또는 Docker Desktop 메모리 설정을 확인하세요."
  fi
  set_ollama_image
  if "${DOCKER[@]}" image inspect "$OLLAMA_IMAGE" >/dev/null 2>&1; then
    say "Ollama 이미지를 캐시에서 재사용합니다 ($OLLAMA_IMAGE)."
    if "${DOCKER[@]}" image inspect "algae-agent-app:$(cat "$ROOT/VERSION")" >/dev/null 2>&1; then cached=1; fi
  elif [ -n "${CPU_ARCHIVE_IMPORT:-}" ]; then
    say '로컬 CPU 경량 아카이브를 사용할 예정입니다 (Ollama 이미지 추가 전송 0바이트).'
  elif [ "$OLLAMA_IMAGE" = ollama/ollama:0.40.7 ]; then
    say 'Ollama 이미지 다운로드 예정 (linux/amd64 압축 전송량 약 3.37GB, 공통 레이어는 재사용).'
  else say "선택 이미지 다운로드 예정: $OLLAMA_IMAGE (크기는 해당 배포에 따름)."; fi
  volume="$("${DOCKER[@]}" volume ls -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.volume=ollama-models 2>/dev/null)" || { preflight_fail 'Docker 모델 볼륨 정보를 확인할 수 없습니다.'; return; }
  volume="$(printf '%s\n' "$volume" | awk -v expected="${project}_ollama-models" '$0 == expected { print; exit }')"
  if [ -n "$volume" ]; then arg="$volume:/models:ro"; else arg='/models'; fi
  say "Docker 데이터·모델 볼륨의 여유 공간을 검사합니다 (소형 검사 이미지 busybox:1.37.0)."
  local service_limits llm_sha embed_sha
  if ! service_limits="$(configured_limits)"; then preflight_fail 'Compose의 서비스 메모리 제한을 읽지 못했습니다.'; fi
  llm_sha="$(sed -n '/"role": *"llm"/s/.*"digest": *"\([a-f0-9]*\)".*/\1/p' "$ROOT/config/models.json")"
  embed_sha="$(sed -n '/"role": *"embedding"/s/.*"digest": *"\([a-f0-9]*\)".*/\1/p' "$ROOT/config/models.json")"
  probe_output="$("${DOCKER[@]}" run --rm --network none --read-only -i -v "$arg" busybox:1.37.0 sh -s -- "$min" "$DISK_MIN" "$cached" "$llm_sha" "$embed_sha" "${service_limits:-none}" < "$ROOT/scripts/resource-probe.sh")" || code=$?
  probe_output="$(printf '%s' "$probe_output" | sed -e 's/CACHE=candidate/설치 기록 있음 (해시 확인 예정)/g' -e 's/DOWNLOAD_ESTIMATE=/처음 받을 경우 약 /g' -e 's/RAM_MIN=/메모리 정책=/g' -e 's/DISK_MIN=/디스크 정책=/g' -e 's/MODEL_CACHE=/설치 기록=/g' -e 's/ MIN=/ 필요=/g' -e 's/LIMIT=/서비스 한도=/g' -e 's/RAM=/허용 메모리=/g' -e 's/FREE=/현재 여유 메모리=/g' -e 's/DISK=/저장소 여유=/g')"
  say "Docker 점검: ${probe_output:-확인 불가}"
  requirements_record "preflight_mode=$ACCELERATOR"
  case "$code" in
    0) ;;
    21) preflight_fail "컨테이너 메모리가 정책 ${min}GiB에 미달합니다." ;;
    22) preflight_fail 'Docker 이미지·모델 저장소에 여유 공간이 부족합니다. Docker 데이터 디스크의 여유를 확보하세요.' ;;
    24) preflight_fail 'Compose 서비스별 메모리 제한이 배포 정책에 미달하거나 값을 해석할 수 없습니다. app·ollama의 mem_limit 또는 deploy.resources.limits.memory를 확인하세요.' ;;
    23) preflight_fail '현재 컨테이너에서 사용 가능한 메모리가 1GiB 미만입니다. 실행 중인 다른 작업을 확인하세요.' ;;
    *) preflight_fail '검사 컨테이너에서 자원을 측정하지 못했습니다. Docker 연결·소형 이미지 다운로드를 확인하세요.' ;;
  esac
  if [ "$ACCELERATOR" = nvidia ]; then
    if ! "${DOCKER[@]}" run --rm --network none --read-only --gpus "device=$NVIDIA_DEVICE_ID" busybox:1.37.0 sh -c 'test -c /dev/dxg || test -c /dev/nvidiactl'; then
      if [ "$REQUESTED_ACCELERATOR" = auto ]; then
        say 'Docker에서 선택한 GPU에 접근할 수 없어 CPU 설치 기준을 다시 검사합니다.'
        ACCELERATOR=cpu; check_capacity
      else die 'Docker가 지정한 NVIDIA 장치에 접근할 수 없습니다. 드라이버·Container Toolkit 또는 WSL 2 GPU 지원을 확인하세요.'; fi
    fi
  fi
}

prepare_hardware() {
  CPU_RAM_MIN="$(preflight_setting DEPLOY_CPU_MIN_GIB 12)" || die 'DEPLOY_CPU_MIN_GIB는 양의 정수여야 합니다.'
  GPU_RAM_MIN="$(preflight_setting DEPLOY_GPU_MIN_GIB 8)" || die 'DEPLOY_GPU_MIN_GIB는 양의 정수여야 합니다.'
  GPU_VRAM_MIN="$(preflight_setting DEPLOY_GPU_VRAM_MIN_GIB 8)" || die 'DEPLOY_GPU_VRAM_MIN_GIB는 양의 정수여야 합니다.'
  DISK_MIN="$(preflight_setting DEPLOY_DISK_MIN_GIB 12)" || die 'DEPLOY_DISK_MIN_GIB는 양의 정수여야 합니다.'
  SKIP_PREFLIGHT="$(read_setting DEPLOY_SKIP_PREFLIGHT 0)"
  case "$SKIP_PREFLIGHT" in 0|1) ;; *) die 'DEPLOY_SKIP_PREFLIGHT에는 0 또는 1을 입력하세요.' ;; esac
  choose_accelerator
  check_capacity
  load_cpu_archive
  say "선택 모드: $ACCELERATOR (요청: $REQUESTED_ACCELERATOR)."
}

start_ollama() {
  local code=0 running project="${COMPOSE_PROJECT_NAME:-$(read_setting COMPOSE_PROJECT_NAME algae-agent)}"
  STARTED_OLLAMA_HERE=0
  if [ "$REQUESTED_ACCELERATOR" = auto ] && [ "$ACCELERATOR" = nvidia ]; then
    if running="$("${DOCKER[@]}" ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=ollama)" && [ -z "$running" ]; then STARTED_OLLAMA_HERE=1; fi
  fi
  compose up -d ollama || code=$?
  [ "$code" -ne 0 ] || return 0
  if [ "$REQUESTED_ACCELERATOR" = auto ] && [ "$ACCELERATOR" = nvidia ]; then
    requirements_classify "$(cat "$CURRENT_COMMAND_LOG")"
    case "$DIAG_KIND" in gpu_missing|gpu_memory) switch_to_cpu; return ;; esac
  fi
  return "$code"
}

switch_to_cpu() {
  say '선택한 GPU로 Ollama 추론을 시작할 수 없습니다. CPU 사용 조건을 다시 검사합니다.'
  local running project="${COMPOSE_PROJECT_NAME:-$(read_setting COMPOSE_PROJECT_NAME algae-agent)}"
  if [ "${STARTED_OLLAMA_HERE:-0}" = 1 ]; then
    if running="$("${DOCKER[@]}" ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=app)" && [ -z "$running" ]; then
      compose stop ollama
    fi
  fi
  ACCELERATOR=cpu
  check_capacity
  load_cpu_archive
  configure_compose
  compose up -d ollama
}

verify_accelerator() {
  [ "$ACCELERATOR" = nvidia ] || return 0
  local code=0
  say '선택한 NVIDIA 장치에서 모델을 로드하고 실제 추론 장치를 확인합니다.'
  compose run --rm --no-deps app python /opt/deploy/bootstrap.py verify-accelerator || code=$?
  if [ "$code" -eq 42 ]; then
    if [ "$REQUESTED_ACCELERATOR" = auto ]; then switch_to_cpu
    else die '지정한 GPU에서 모델을 가속하지 못했습니다. 드라이버·VRAM을 확인하거나 ACCELERATOR=cpu로 다시 시작하세요.'; fi
  else return "$code"; fi
}
