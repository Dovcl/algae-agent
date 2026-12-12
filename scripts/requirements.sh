#!/usr/bin/env bash
# Read-only startup guidance. Compatible with macOS system Bash 3.2.
# Never source .env, alter machine settings, or write raw logs to the report.

requirements_number() { case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }
requirements_matches() {
  # Read every line (no grep -q early close/SIGPIPE with pipefail enabled).
  printf '%s\n' "$1" | LC_ALL=C grep -E "$2" >/dev/null
}
requirements_gib() {
  if requirements_number "${1:-}"; then awk -v bytes="$1" 'BEGIN { printf "%.1f GiB", bytes / 1073741824 }'; else printf '확인 불가'; fi
}

# Override this small reader in tests, without modifying host files.
requirements_meminfo() { cat /proc/meminfo 2>/dev/null; }
requirements_host() {
  local system info total available page_size pages
  HOST_RAM_TOTAL='' HOST_RAM_AVAILABLE='' HOST_CPU_LOGICAL='' HOST_DISK_AVAILABLE=''
  system="$(uname -s 2>/dev/null || true)"
  if [ "$system" = Linux ]; then
    info="$(requirements_meminfo 2>/dev/null || true)"
    HOST_RAM_TOTAL="$(printf '%s\n' "$info" | awk '$1=="MemTotal:" && $2~/^[0-9]+$/ { printf "%.0f", $2*1024; exit }')"
    HOST_RAM_AVAILABLE="$(printf '%s\n' "$info" | awk '$1=="MemAvailable:" && $2~/^[0-9]+$/ { printf "%.0f", $2*1024; exit }')"
    HOST_CPU_LOGICAL="$(getconf _NPROCESSORS_ONLN 2>/dev/null || true)"
  elif [ "$system" = Darwin ]; then
    HOST_RAM_TOTAL="$(sysctl -n hw.memsize 2>/dev/null || true)"
    HOST_CPU_LOGICAL="$(sysctl -n hw.logicalcpu 2>/dev/null || true)"
    # Free + inactive + speculative pages are an estimate, not a memory promise.
    info="$(vm_stat 2>/dev/null || true)"
    page_size="$(printf '%s\n' "$info" | sed -n 's/.*page size of \([0-9][0-9]*\) bytes.*/\1/p')"
    pages="$(printf '%s\n' "$info" | awk '/^Pages (free|inactive|speculative):/ { gsub(/\./,"",$NF); if ($NF~/^[0-9]+$/) { n++; count+=$NF } } END { if (n) printf "%.0f",count }')"
    if requirements_number "$page_size" && requirements_number "$pages"; then
      HOST_RAM_AVAILABLE="$(awk -v pages="$pages" -v size="$page_size" 'BEGIN { printf "%.0f",pages*size }')"
    fi
  fi
  HOST_DISK_AVAILABLE="$(df -Pk "$ROOT" 2>/dev/null | awk 'NR>1 && $4~/^[0-9]+$/ { value=$4 } END { if (value!="") printf "%.0f",value*1024 }' || true)"
  requirements_number "$HOST_RAM_TOTAL" || HOST_RAM_TOTAL=''
  requirements_number "$HOST_RAM_AVAILABLE" || HOST_RAM_AVAILABLE=''
  requirements_number "$HOST_CPU_LOGICAL" || HOST_CPU_LOGICAL=''
  requirements_number "$HOST_DISK_AVAILABLE" || HOST_DISK_AVAILABLE=''
  return 0
}

requirements_record() {
  if [ -n "${REQUIREMENTS_REPORT_PATH:-}" ]; then
    printf '%s\n' "$*" >> "$REQUIREMENTS_REPORT_PATH" 2>/dev/null || true
  fi
  return 0
}

requirements_intro() {
  local stamp gpu_memory gpu_id
  REQUIREMENTS_REPORT_PATH=''
  stamp="$(date -u +%Y%m%d-%H%M%S 2>/dev/null || printf unknown)"
  if mkdir -p "$ROOT/.runtime" 2>/dev/null; then
    REQUIREMENTS_REPORT_PATH="$ROOT/.runtime/requirements-report-$stamp-$$.txt"
    if ! (umask 077; : > "$REQUIREMENTS_REPORT_PATH") 2>/dev/null; then REQUIREMENTS_REPORT_PATH=''; fi
  fi
  requirements_host
  printf '\n[환경 안내] 권장: PC RAM 32GB / CPU 6코어 / SSD 여유 50GB\n'
  printf '[환경 안내] NVIDIA GPU는 선택 사항이며 사용 시 VRAM 16GB를 권장합니다.\n'
  printf '[준비 사항] 64비트 Linux/macOS와 Docker의 Linux 컨테이너 실행 환경이 필요합니다.\n'
  printf '[설치 안내] 최초 준비에는 인터넷이 필요합니다. 모델 약 6GB 외에 이미지·빌드 캐시 공간도 필요하며, 설치 중 관리자 권한 요청이 표시될 수 있습니다.\n'
  printf '[안내] 계획용 추정치이며 실측 최소 사양이 아닙니다. 권장 미달만으로 설치를 막지 않습니다.\n'
  printf '[PC 메모리] 전체 %s / 현재 사용 가능 추정 %s\n' "$(requirements_gib "$HOST_RAM_TOTAL")" "$(requirements_gib "$HOST_RAM_AVAILABLE")"
  printf '[PC CPU] 논리 CPU %s개 (물리 코어 수는 이 검사로 확인하지 않음)\n' "${HOST_CPU_LOGICAL:-확인 불가}"
  printf '[배포 위치] 여유 %s (Docker 저장 위치와 다를 수 있음; SSD 여부는 확인하지 않음)\n' "$(requirements_gib "$HOST_DISK_AVAILABLE")"
  if requirements_number "$HOST_RAM_TOTAL" && [ "$HOST_RAM_TOTAL" -lt 32212254720 ]; then
    printf '[주의] PC RAM이 계획용 권장값보다 작습니다. 사용 가능 메모리와 Docker 할당을 확인하세요.\n'
  fi
  if requirements_number "$HOST_CPU_LOGICAL" && [ "$HOST_CPU_LOGICAL" -lt 6 ]; then
    printf '[주의] 논리 CPU가 6개보다 적습니다. CPU 추론은 오래 걸릴 수 있습니다.\n'
  fi
  if requirements_number "$HOST_DISK_AVAILABLE" && [ "$HOST_DISK_AVAILABLE" -lt 50000000000 ]; then
    printf '[주의] 배포 위치의 여유 공간이 권장 50GB보다 작습니다. Docker 저장 공간도 별도로 확인하세요.\n'
  fi
  requirements_record "host_ram_total_bytes=${HOST_RAM_TOTAL:-unknown}"
  requirements_record "host_ram_available_bytes=${HOST_RAM_AVAILABLE:-unknown}"
  requirements_record "host_cpu_logical=${HOST_CPU_LOGICAL:-unknown}"
  requirements_record "deployment_disk_available_bytes=${HOST_DISK_AVAILABLE:-unknown}"
  if [ "${ACCELERATOR:-cpu}" = nvidia ]; then
    gpu_id="${NVIDIA_DEVICE_ID:-0}"
    gpu_memory=''
    if command -v nvidia-smi >/dev/null 2>&1; then
      gpu_memory="$(nvidia-smi -i "$gpu_id" --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | awk 'NR==1 && $1~/^[0-9]+$/ { printf "%.0f",$1*1048576 }' || true)"
    fi
    if requirements_number "$gpu_id"; then
      printf '[선택 GPU] NVIDIA 장치 %s / VRAM %s\n' "$gpu_id" "$(requirements_gib "$gpu_memory")"
    else
      printf '[선택 GPU] NVIDIA 모드 / VRAM %s (장치 식별자는 .env에서 확인)\n' "$(requirements_gib "$gpu_memory")"
    fi
    if ! requirements_number "$gpu_memory"; then
      printf '[주의] 선택한 NVIDIA GPU를 확인하지 못했습니다. 장치 번호·드라이버·컨테이너 접근 상태를 확인하세요.\n'
    elif [ "$gpu_memory" -lt 16106127360 ]; then
      printf '[주의] 선택 GPU의 VRAM이 계획용 권장값보다 작습니다.\n'
    fi
    requirements_record 'accelerator=nvidia'
    requirements_record "selected_gpu_vram_bytes=${gpu_memory:-unknown}"
  elif [ "${ACCELERATOR:-cpu}" = auto ]; then
    printf '[GPU] Docker가 준비되면 NVIDIA 장치와 컨테이너 접근 상태를 검사합니다.\n'
  else
    printf '[GPU] CPU 모드: NVIDIA GPU가 없어도 실행할 수 있습니다.\n'
    requirements_record 'accelerator=cpu'
  fi
  if [ -n "$REQUIREMENTS_REPORT_PATH" ]; then printf '[환경 보고서] %s\n' "$REQUIREMENTS_REPORT_PATH"; fi
  return 0
}

requirements_docker() {
  local info memory cpus os root
  info="$("${DOCKER[@]}" info --format '{{.MemTotal}}|{{.NCPU}}|{{.OSType}}|{{.DockerRootDir}}' 2>/dev/null || true)"
  IFS='|' read -r memory cpus os root <<EOF
$info
EOF
  requirements_number "${memory:-}" || memory=''
  DOCKER_RAM_BYTES="$memory"
  requirements_number "${cpus:-}" || cpus=''
  printf '[Docker/WSL VM] 메모리 %s / 논리 CPU %s개 (PC 전체 RAM과 별도)\n' "$(requirements_gib "$memory")" "${cpus:-확인 불가}"
  printf '[Docker 저장공간] docker info는 디스크 여유를 알려주지 않습니다. 앱 컨테이너 점검에서 별도로 확인합니다.\n'
  if requirements_number "$memory" && [ "$memory" -lt 16106127360 ]; then
    printf '[주의] Docker/WSL 메모리가 계획용 권장 할당량 16 GiB보다 작습니다. Docker/WSL 설정을 확인하세요.\n'
  fi
  requirements_record "docker_memory_bytes=${memory:-unknown}"
  requirements_record "docker_cpu_logical=${cpus:-unknown}"
  # Do not include arbitrary daemon labels, paths, errors, or environment values.
  case "${os:-}" in linux|windows) requirements_record "docker_os=$os" ;; *) requirements_record 'docker_os=unknown' ;; esac
  return 0
}

requirements_classify() {
  local text="$1" oom="${2:-false}" lower
  lower="$(printf '%s' "$text" | LC_ALL=C tr '[:upper:]' '[:lower:]')"
  DIAG_KIND=unknown
  DIAG_MESSAGE='시작 실패 원인을 현재 정보만으로 확정하지 못했습니다.'
  DIAG_ACTION='실패 단계의 첫 오류와 로그를 확인하세요. 제한 시간 초과나 종료 코드 137만으로 RAM 부족을 판단하지 않습니다.'
  if [[ "$lower" == *'cuda out of memory'* || "$lower" == *'cuda error: out of memory'* || "$lower" == *'cuda_error_out_of_memory'* || "$lower" == *'hip out of memory'* || "$lower" == *'cublas_status_alloc_failed'* || "$lower" == *'cudamalloc failed'* || "$lower" == *'failed to allocate cuda'* || "$lower" == *'unable to allocate cuda'* || "$lower" == *'insufficient vram'* || "$lower" == *'not enough vram'* ]]; then
    DIAG_KIND=gpu_memory
    DIAG_MESSAGE='GPU 메모리 부족 또는 GPU 메모리 할당 실패가 확인되었습니다.'
    DIAG_ACTION='선택 GPU의 VRAM과 다른 GPU 작업을 확인하세요. 필요하면 GPU 작업을 종료하거나 .env의 ACCELERATOR=cpu로 변경한 뒤 재시작하세요.'
  elif [[ "$lower" == *'no space left on device'* || "$lower" == *'enospc'* || "$lower" == *'disk quota exceeded'* || "$lower" == *'no free inodes'* ]]; then
    DIAG_KIND=disk
    DIAG_MESSAGE='저장 공간·할당량 또는 inode 부족 오류가 확인되었습니다.'
    DIAG_ACTION='실패한 Docker 저장 위치의 여유 공간·할당량·inode를 확인하세요. 배포 폴더와 Docker 모델 볼륨의 저장 위치는 다를 수 있습니다.'
    if [[ "$lower" == *'inotify'* || "$lower" == *'file watchers'* || "$lower" == *'file watcher limit'* ]]; then
      DIAG_KIND=resource_limit
      DIAG_MESSAGE='파일 감시자(inotify) 자원 한도 오류가 확인되었습니다.'
      DIAG_ACTION='파일 감시자 한도와 사용량을 확인하세요. 이 ENOSPC 오류는 디스크 용량 부족과 다를 수 있습니다.'
    fi
  elif [[ "$oom" == true || "$oom" == 1 || "$lower" == *'out of memory'* || "$lower" == *'cannot allocate memory'* || "$lower" == *"can't allocate memory"* || "$lower" == *'memoryerror'* || "$lower" == *'std::bad_alloc'* || "$lower" == *'failed to allocate memory'* || "$lower" == *'requires more system memory'* ]]; then
    DIAG_KIND=memory
    DIAG_MESSAGE='메모리 부족 또는 메모리 할당 실패가 확인되었습니다.'
    DIAG_ACTION='다른 프로그램의 메모리 사용과 Docker/WSL 메모리 한도를 확인하세요. 호스트 RAM과 컨테이너 가용 메모리는 다르며 모델·문맥에 추가 메모리가 필요합니다.'
  elif requirements_matches "$lower" 'could not select device driver.*gpu|no compatible gpus|no nvidia gpu.*(found|detected|available)|no cuda-capable device|couldn.t communicate with the nvidia driver|nvidia-smi has failed|nvidia driver.*(not found|not installed|insufficient|failed|unavailable)|nvidia-container-cli.*(initialization error|no devices|driver error|driver.*failed)|cuda driver version is insufficient|unknown runtime specified.*nvidia|could not load libcuda|invalid device ordinal'; then
    DIAG_KIND=gpu_missing
    DIAG_MESSAGE='선택한 NVIDIA GPU 또는 드라이버에 접근하지 못했습니다.'
    DIAG_ACTION='GPU 번호·NVIDIA 드라이버·Container Toolkit을 확인하세요. GPU가 필요하지 않으면 .env에서 ACCELERATOR=cpu를 선택하고 재시작하세요.'
  elif requirements_matches "$lower" 'hcs_e_hyperv_not_installed|0x80370102|hardware virtuali[sz]ation (is )?(not enabled|disabled|not supported)|virtuali[sz]ation (support is |is )?(disabled|not enabled|not supported)|wsl ?2 is not supported with your current machine configuration|virtual machine platform.*(disabled|not enabled)'; then
    DIAG_KIND=virtualization
    DIAG_MESSAGE='가상화 또는 WSL 실행 조건 관련 오류가 확인되었습니다.'
    DIAG_ACTION='BIOS/UEFI 가상화, WSL 설치 상태와 재부팅 안내를 확인하세요. 기존 WSL 배포판을 삭제할 필요는 없습니다.'
  elif [[ "$lower" == *'illegal instruction'* ]]; then
    DIAG_KIND=cpu_instruction
    DIAG_MESSAGE='CPU 명령어 실행 오류가 확인되었습니다.'
    DIAG_ACTION='PC CPU 아키텍처와 이미지·패키지의 지원 명령어를 확인하세요. RAM 부족으로 단정하지 마세요.'
  elif [[ "$lower" == *'certificate_verify_failed'* || "$lower" == *'certificate verify failed'* || "$lower" == *'self-signed certificate'* || "$lower" == *'certificate signed by unknown authority'* || "$lower" == *'unable to get local issuer certificate'* || "$lower" == *'tls handshake failed'* || "$lower" == *'tls handshake error'* ]]; then
    DIAG_KIND=tls
    DIAG_MESSAGE='TLS 연결 또는 인증서 검증 오류가 확인되었습니다.'
    DIAG_ACTION='승인된 CA·프록시 설정과 매뉴얼의 인증서 오류 절차를 확인하세요. TLS 검증을 끄거나 패키지 버전을 임의 변경하지 마세요.'
  elif [[ "$lower" == *'network is unreachable'* || "$lower" == *'could not resolve host'* || "$lower" == *'temporary failure in name resolution'* || "$lower" == *'name or service not known'* || "$lower" == *'connection refused'* || "$lower" == *'connection reset'* || "$lower" == *'connection timed out'* || "$lower" == *'connecttimeout'* ]]; then
    DIAG_KIND=network
    DIAG_MESSAGE='네트워크 연결 오류가 확인되었습니다.'
    DIAG_ACTION='인터넷·DNS·프록시와 해당 서비스의 실행 상태를 확인하세요. 메모리 부족의 근거는 아닙니다.'
  fi
  return 0
}

requirements_failure() {
  local code="${1:-1}" phase="${2:-unknown}" message="${3:-}" evidence='' file='' runtime=false runtime_evidence=''
  local ids='' id state finished flag running current_oom=false attempt="${ATTEMPT_STARTED_AT:-}" stamp
  local LC_ALL=C
  # Keep report metadata allowlisted, and never copy caller error text into it.
  case "$phase" in initialize|config|host|docker|certificates|build|resources|assets|ollama|models|app|ready|idle|readiness|runtime|start|bootstrap|agent|install|wsl|watcher) ;; *) phase=unknown ;; esac
  if [ "$phase" = build ]; then
    file="${CURRENT_BUILD_LOG:-}"
  elif [ "${CURRENT_FAILURE_LOG+x}" = x ]; then
    # Defined-but-empty means no failed command evidence. Do not reuse earlier
    # warnings/transient failures from the human-readable full attempt log.
    file="$CURRENT_FAILURE_LOG"
  else
    file="${CURRENT_START_LOG:-}"
  fi
  if [ -n "$file" ] && [ -f "$file" ]; then evidence="$(tail -n 160 "$file" 2>/dev/null || true)"; fi
  case "$phase" in resources|assets|ollama|models|app|ready|idle|readiness|runtime|start|bootstrap|agent) runtime=true ;; esac
  if [ "$runtime" = true ] && [[ "$attempt" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]; then
    runtime_evidence="$("${DOCKER[@]}" compose "${COMPOSE[@]}" logs --no-color --since "$attempt" --tail 80 app ollama 2>/dev/null || true)"
    ids="$("${DOCKER[@]}" compose "${COMPOSE[@]}" ps -a -q app ollama 2>/dev/null || true)"
    for id in $ids; do
      # Docker IDs are hex, never options or shell code.
      case "$id" in ''|*[!a-fA-F0-9]*) continue ;; esac
      [ "${#id}" -ge 12 ] && [ "${#id}" -le 64 ] || continue
      state="$("${DOCKER[@]}" inspect --format '{{.State.OOMKilled}}|{{.State.FinishedAt}}|{{.State.Running}}' "$id" 2>/dev/null || true)"
      IFS='|' read -r flag finished running <<EOF
$state
EOF
      if [ "${flag:-}" = true ] && [ "${running:-}" = false ] && [[ "${finished:-}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$ ]]; then
        stamp="${finished:0:19}"
        if [[ "$stamp" > "${attempt:0:19}" || "$stamp" == "${attempt:0:19}" ]]; then current_oom=true; fi
      fi
    done
  fi
  # A concrete failed-command error takes precedence over prior transient
  # container messages in the same attempt. Container evidence is a fallback.
  requirements_classify "$message
$evidence" false
  if [ "$DIAG_KIND" = unknown ]; then requirements_classify "$runtime_evidence" "$current_oom"; fi
  printf '\n[시작 실패 안내] %s\n[권장 조치] %s\n' "$DIAG_MESSAGE" "$DIAG_ACTION"
  requirements_number "$code" || code=unknown
  requirements_record "phase=$phase"
  requirements_record "exit_code=$code"
  requirements_record "kind=$DIAG_KIND"
  requirements_record "reason=$DIAG_MESSAGE"
  requirements_record "action=$DIAG_ACTION"
  if [ -n "${REQUIREMENTS_REPORT_PATH:-}" ]; then printf '[환경 보고서] %s\n' "$REQUIREMENTS_REPORT_PATH"; fi
  return 0
}
