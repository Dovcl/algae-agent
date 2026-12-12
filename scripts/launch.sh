#!/usr/bin/env bash
# Bash 3.2 compatible (including the system Bash shipped with macOS).
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ACTION="${1:-start}"
DOCKER=(docker)
COMPOSE=()
OS="$(uname -s)"
source "$ROOT/scripts/lifecycle.sh"
source "$ROOT/scripts/requirements.sh"
source "$ROOT/scripts/preflight.sh"
DEPLOY_PHASE=initialize
CURRENT_START_LOG=''
CURRENT_BUILD_LOG=''
CURRENT_COMMAND_LOG=''
CURRENT_FAILURE_LOG=''
ATTEMPT_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
trap release_lifecycle_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

say() { printf '\n[ALGENT] %s\n' "$*"; }
startup_failure() {
  local code="$1" message="${2:-실행 단계가 실패했습니다.}"
  trap - ERR
  set +e
  if [ "$ACTION" = start ]; then
    requirements_failure "$code" "$DEPLOY_PHASE" "$message"
  fi
  exit "$code"
}
trap 'startup_failure "$?"' ERR
die() { printf '\n[ERROR] %s\n' "$*" >&2; startup_failure 1 "$*"; }
case "$ACTION" in start|stop|status|logs|doctor) ;; *) die "사용법: bash start.sh [start|stop|status|logs|doctor]" ;; esac

# Configuration is data, never executed. Only these launcher scalar settings
# are read here; Docker Compose reads the rest of .env itself.
read_setting() {
  local key="$1" fallback="$2"
  awk -v key="$key" -v fallback="$fallback" '
    BEGIN { result=fallback }
    { line=$0; sub(/\r$/, "", line) }
    line ~ "^[[:space:]]*" key "[[:space:]]*=" {
      sub(/^[^=]*=[[:space:]]*/, "", line)
      sub(/[[:space:]]+#.*$/, "", line)
      sub(/[[:space:]]*$/, "", line)
      if (line ~ /^".*"$/ || line ~ /^\047.*\047$/) line=substr(line,2,length(line)-2)
      result=line
    }
    END { print result }
  ' "$ROOT/.env"
}

ensure_config() {
  if [ ! -f "$ROOT/.env" ]; then
    [ -f "$ROOT/.env.example" ] || die ".env.example이 없습니다. 배포 ZIP 전체를 먼저 풀어 주세요."
    cp "$ROOT/.env.example" "$ROOT/.env"
    chmod 600 "$ROOT/.env"
    say "기본 설정으로 .env를 만들었습니다. 다음 시작부터 기존 설정을 사용합니다."
  fi
  ACCELERATOR="$(read_setting ACCELERATOR cpu)"
  REQUESTED_ACCELERATOR="$ACCELERATOR"
  NVIDIA_DEVICE_ID="$(read_setting NVIDIA_DEVICE_ID 0)"
  APP_PORT="$(read_setting APP_PORT 8100)"
  STARTUP_TIMEOUT="$(read_setting STARTUP_TIMEOUT 900)"
  IDLE_SHUTDOWN_MINUTES="$(read_setting IDLE_SHUTDOWN_MINUTES 30)"
  case "$ACCELERATOR" in auto|cpu|nvidia) ;; *) die ".env의 ACCELERATOR는 auto, cpu, nvidia 중 하나여야 합니다." ;; esac
  case "$APP_PORT" in ''|*[!0-9]*) die "APP_PORT에 포트 번호를 입력하세요." ;; esac
  case "$STARTUP_TIMEOUT" in ''|*[!0-9]*) die "STARTUP_TIMEOUT에 대기 시간(초)을 입력하세요." ;; esac
  case "$IDLE_SHUTDOWN_MINUTES" in ''|*[!0-9]*) die "IDLE_SHUTDOWN_MINUTES에는 0~10080의 정수를 입력하세요." ;; esac
  [ "${#IDLE_SHUTDOWN_MINUTES}" -le 5 ] || die "IDLE_SHUTDOWN_MINUTES에는 0~10080의 정수를 입력하세요."
  IDLE_SHUTDOWN_MINUTES=$((10#$IDLE_SHUTDOWN_MINUTES))
  [ "$IDLE_SHUTDOWN_MINUTES" -le 10080 ] || die "IDLE_SHUTDOWN_MINUTES에는 0~10080의 정수를 입력하세요."
  # Avoid shell octal interpretation and arithmetic overflow on malformed input.
  [ "${#APP_PORT}" -le 5 ] || die "APP_PORT에는 1~65535의 정수를 입력하세요."
  [ "${#STARTUP_TIMEOUT}" -le 5 ] || die "STARTUP_TIMEOUT에는 1~86400초를 입력하세요."
  APP_PORT=$((10#$APP_PORT))
  STARTUP_TIMEOUT=$((10#$STARTUP_TIMEOUT))
  [ "$APP_PORT" -ge 1 ] && [ "$APP_PORT" -le 65535 ] || die "APP_PORT에는 1~65535의 정수를 입력하세요."
  [ "$STARTUP_TIMEOUT" -ge 1 ] && [ "$STARTUP_TIMEOUT" -le 86400 ] || die "STARTUP_TIMEOUT에는 1~86400초를 입력하세요."
  # Keep Compose interpolation and our readiness URL aligned even if the host
  # shell exports variables with the same generic names.
  export APP_PORT ACCELERATOR STARTUP_TIMEOUT IDLE_SHUTDOWN_MINUTES
  APP_URL="http://127.0.0.1:$APP_PORT"
}

docker_available() {
  command -v docker >/dev/null 2>&1 && return 0
  if [ "$OS" = Darwin ] && [ -x /Applications/Docker.app/Contents/Resources/bin/docker ]; then
    export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"
    return 0
  fi
  return 1
}

ensure_docker() {
  if ! docker_available; then
    [ "$ACTION" = start ] || die "Docker가 없습니다. 시작 파일을 먼저 실행하세요."
    case "$OS" in
      Linux)
        say "Docker 공식 저장소에서 Engine과 Compose를 설치합니다. 관리자 권한이 필요합니다."
        bash "$ROOT/scripts/install-docker.sh"
        ;;
      Darwin)
        say 'Docker Desktop 이용 조건: https://docs.docker.com/subscription-billing/desktop-license/ (정부기관·기관 공동 사용은 조직 계약을 확인하세요).'
        printf '이 PC에서 Docker Desktop 설치를 계속할까요? [y/N] '
        if ! IFS= read -r answer || { [ "$answer" != y ] && [ "$answer" != Y ]; }; then die 'Docker Desktop 설치를 취소했습니다.'; fi
        if command -v brew >/dev/null 2>&1; then
          say "Homebrew로 Docker Desktop을 설치합니다. macOS 관리자 승인 창을 확인하세요."
          brew install --cask docker-desktop
        else
          open 'https://docs.docker.com/desktop/setup/install/mac-install/'
          die "공식 페이지에서 Docker Desktop을 설치하고 한 번 연 뒤 START.command를 다시 실행하세요."
        fi
        ;;
      *) die "이 실행기에서 지원하지 않는 운영체제입니다: $OS. Windows는 START.bat를 사용하세요." ;;
    esac
    docker_available || die "Docker 명령을 찾지 못했습니다. 설치를 마친 후 시작 파일을 다시 실행하세요."
  fi
  if ! docker info >/dev/null 2>&1; then
    if [ "$OS" = Darwin ] && [ "$ACTION" = start ]; then
      say "Docker Desktop을 시작합니다. 처음 실행 설정을 완료하세요."
      open -a Docker
      local attempt=0
      while ! docker info >/dev/null 2>&1; do
        attempt=$((attempt + 1))
        [ "$attempt" -le 120 ] || die "Docker Desktop이 240초 안에 준비되지 않았습니다. 초기 설정 후 다시 시작하세요."
        sleep 2
      done
    elif [ "$OS" = Linux ]; then
      # A first install often needs sudo until the user logs in again. Do not
      # alter group membership or permissions on the Docker socket.
      if [ "$(id -u)" -eq 0 ]; then
        if [ "$ACTION" = start ]; then
          if command -v systemctl >/dev/null 2>&1; then systemctl start docker; else service docker start; fi
        fi
      elif command -v sudo >/dev/null 2>&1; then
        say "관리자 권한으로 Docker를 확인합니다."
        sudo -v
        DOCKER=(sudo docker)
        if ! "${DOCKER[@]}" info >/dev/null 2>&1 && [ "$ACTION" = start ]; then
          if command -v systemctl >/dev/null 2>&1; then sudo systemctl start docker; else sudo service docker start; fi
        fi
      fi
    fi
  fi
  "${DOCKER[@]}" info >/dev/null 2>&1 || die "Docker에 연결할 수 없습니다. Docker Desktop/Engine을 실행하고 다시 시도하세요."
  "${DOCKER[@]}" compose version >/dev/null 2>&1 || die "Docker Compose v2가 필요합니다. Docker Desktop 또는 docker-compose-plugin을 설치하세요."
}

compose() {
  local codes=()
  if [ "$ACTION" = start ] && [ -n "$CURRENT_START_LOG" ]; then
    CURRENT_FAILURE_LOG=''
    : > "$CURRENT_COMMAND_LOG"
    if "${DOCKER[@]}" compose "${COMPOSE[@]}" "$@" 2>&1 | tee -a "$CURRENT_START_LOG" "$CURRENT_COMMAND_LOG"; then
      codes=("${PIPESTATUS[@]}")
    else
      codes=("${PIPESTATUS[@]}")
    fi
    if [ "${codes[0]}" -ne 0 ]; then
      CURRENT_FAILURE_LOG="$CURRENT_COMMAND_LOG"
      return "${codes[0]}"
    fi
    return "${codes[1]}"
  fi
  "${DOCKER[@]}" compose "${COMPOSE[@]}" "$@"
}

configure_compose() {
  COMPOSE=(--project-directory "$ROOT" --env-file "$ROOT/.env" -f "$ROOT/compose.yaml")
  if [ "$ACCELERATOR" = nvidia ]; then
    [ "$OS" != Darwin ] || die "macOS Docker에서는 CPU 모드를 사용하세요 (ACCELERATOR=cpu)."
    COMPOSE+=(-f "$ROOT/compose.gpu.yaml")
  fi
  compose config --quiet
}

build_app() {
  local stamp build_log suffix=1
  local pipeline_status=()
  mkdir -p "$ROOT/.runtime"
  stamp="$(date +%Y%m%d-%H%M%S)"
  build_log="$ROOT/.runtime/build-$stamp.log"
  while [ -e "$build_log" ]; do
    build_log="$ROOT/.runtime/build-$stamp-$suffix.log"
    suffix=$((suffix + 1))
  done
  : > "$build_log"
  CURRENT_BUILD_LOG="$build_log"
  chmod 600 "$build_log"
  say "전체 빌드 로그: $build_log"
  # BuildKit sends progress and the first pip error to stderr. Preserve both
  # streams and the Docker exit code, even though tee is the last command.
  if compose --progress plain build app 2>&1 | tee "$build_log"; then
    pipeline_status=("${PIPESTATUS[@]}")
  else
    pipeline_status=("${PIPESTATUS[@]}")
  fi
  if [ "${pipeline_status[0]}" -ne 0 ]; then
    printf '\n[ERROR] Docker 빌드 실패 (종료 %s). 전체 빌드 로그: %s\n' "${pipeline_status[0]}" "$build_log" >&2
    return "${pipeline_status[0]}"
  fi
  if [ "${pipeline_status[1]}" -ne 0 ]; then
    printf '\n[ERROR] 전체 빌드 로그를 저장할 수 없습니다: %s\n' "$build_log" >&2
    return "${pipeline_status[1]}"
  fi
}

ensure_curl() {
  command -v curl >/dev/null 2>&1 && return
  if [ "$OS" = Linux ] && command -v apt-get >/dev/null 2>&1; then
    say "앱 연결 확인에 필요한 curl을 설치합니다."
    if [ "$(id -u)" -eq 0 ]; then
      apt-get update
      apt-get install -y curl
    elif command -v sudo >/dev/null 2>&1; then
      sudo apt-get update
      sudo apt-get install -y curl
    fi
  fi
  command -v curl >/dev/null 2>&1 || die "curl이 필요합니다. 운영체제 패키지 관리자로 설치한 뒤 다시 시작하세요."
}

wait_ready() {
  command -v curl >/dev/null 2>&1 || die "연결을 확인하려면 curl이 필요합니다. 설치 후 시작 파일을 다시 실행하세요."
  local deadline=$((SECONDS + STARTUP_TIMEOUT))
  local app_id activated=0
  app_id="$(compose ps -q app)"
  say "에이전트 준비를 기다립니다: $APP_URL (최대 ${STARTUP_TIMEOUT}초)."
  while [ "$SECONDS" -lt "$deadline" ]; do
    # Rearm an earlier idle claim under the lifecycle lock, and invalidate
    # detached watchers from earlier START invocations of the same container.
    if [ "$activated" -eq 0 ]; then
      if "${DOCKER[@]}" exec "$app_id" python /opt/deploy/idle.py activate >/dev/null 2>&1; then activated=1; fi
    fi
    if [ "$activated" -eq 1 ] && curl --noproxy '*' -fsS --max-time 5 "$APP_URL/api/deployment/ready" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  compose ps
  compose logs --since "$ATTEMPT_STARTED_AT" --tail 60 app ollama
  die "에이전트 시작 제한 시간을 초과했습니다. bash start.sh logs로 오류를 확인한 뒤 다시 시작하세요."
}

open_browser() {
  if [ "${ALGAE_NO_BROWSER:-0}" = 1 ]; then return; fi
  if [ "$OS" = Darwin ]; then
    open "$APP_URL" || true
  elif command -v xdg-open >/dev/null 2>&1 && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    xdg-open "$APP_URL" >/dev/null 2>&1 || true
  fi
}

start_idle_watch() {
  [ "$IDLE_SHUTDOWN_MINUTES" -ne 0 ] || { say '유휴 자동 종료를 사용하지 않습니다.'; return; }
  local app_id ollama_id instance docker_bin log_file ready_file docker_context='' attempt=0
  app_id="$(compose ps -q app)"
  ollama_id="$(compose ps -q ollama)"
  instance="$("${DOCKER[@]}" exec "$app_id" python /opt/deploy/idle.py instance)"
  case "$app_id:$ollama_id:$instance" in *[!a-f0-9:]*|'') die 'Docker의 유휴 감시 식별 정보가 유효하지 않습니다.' ;; esac
  [ "${#app_id}" -eq 64 ] && [ "${#ollama_id}" -eq 64 ] && [ "${#instance}" -eq 32 ] || die '유휴 자동 종료 대상 컨테이너를 식별하지 못했습니다.'
  docker_bin="$(command -v docker)"
  if [ -z "${DOCKER_HOST:-}" ] || [ "${DOCKER[0]}" = sudo ]; then
    docker_context="$("${DOCKER[@]}" context show)"
    [ -n "$docker_context" ] || die '유휴 자동 종료에 필요한 Docker 접속 정보를 확인하지 못했습니다.'
  fi
  log_file="$ROOT/.runtime/idle-watch-$instance.log"
  ready_file="$ROOT/.runtime/idle-watch-ready-$instance-$$"
  touch "$log_file"
  chmod 600 "$log_file"
  # Detach before releasing the parent lock. Do not inherit its flock fd.
  # When sudo Docker is required, launch the whole monitor while credentials
  # are fresh, so its stop operation does not need a password 30 minutes later.
  if [ "${DOCKER[0]}" = sudo ]; then
    sudo -n true || die '유휴 감시를 시작하기 전에 관리자 권한이 만료되었습니다. 시작 파일을 다시 실행하세요.'
    (LIFECYCLE_MODE=''; exec 9>&-; sudo -n nohup bash "$ROOT/scripts/idle-watch.sh" "$ROOT" "$docker_bin" "$app_id" "$ollama_id" "$instance" "$ready_file" "$docker_context" </dev/null >>"$log_file" 2>&1 &)
  else
    (LIFECYCLE_MODE=''; exec 9>&-; nohup bash "$ROOT/scripts/idle-watch.sh" "$ROOT" "$docker_bin" "$app_id" "$ollama_id" "$instance" "$ready_file" "$docker_context" </dev/null >>"$log_file" 2>&1 &)
  fi
  while [ ! -f "$ready_file" ]; do
    attempt=$((attempt + 1))
    [ "$attempt" -le 10 ] || die "유휴 감시를 시작하지 못했습니다. $log_file 확인 후 다시 실행하세요."
    sleep 1
  done
  rm -f "$ready_file"
  say "사용하지 않으면 ${IDLE_SHUTDOWN_MINUTES}분 후 자동 종료합니다. 감시 로그: $log_file"
}

cd "$ROOT"
if [ "$ACTION" = start ]; then
  mkdir -p "$ROOT/.runtime"
  CURRENT_START_LOG="$ROOT/.runtime/start-$(date +%Y%m%d-%H%M%S)-$$.log"
  CURRENT_COMMAND_LOG="${CURRENT_START_LOG%.log}-command.log"
  : > "$CURRENT_START_LOG"
  : > "$CURRENT_COMMAND_LOG"
  chmod 600 "$CURRENT_START_LOG" "$CURRENT_COMMAND_LOG"
fi
DEPLOY_PHASE=config
ensure_config
if [ "$ACTION" = start ]; then
  validate_engine_settings
  DEPLOY_PHASE=host
  say "ALGENT $(cat "$ROOT/VERSION") · 이용·복구·업데이트·제거 안내: $ROOT/docs/사용자_매뉴얼.md"
  if [ "$OS" = Darwin ]; then say 'Docker Desktop 이용 조건: https://docs.docker.com/subscription-billing/desktop-license/'; fi
  requirements_intro
fi
if [ "$ACTION" = start ] || [ "$ACTION" = stop ]; then acquire_lifecycle_lock "$ROOT" wait; fi
DEPLOY_PHASE=docker
ensure_docker
if [ "$ACTION" = start ]; then
  DEPLOY_PHASE=preflight
  requirements_docker
  prepare_hardware
fi
configure_compose
case "$ACTION" in
  start)
    ensure_curl
    DEPLOY_PHASE=build
    say "화면과 에이전트 실행 환경을 빌드합니다. 첫 설치는 시간이 걸릴 수 있습니다."
    build_app
    DEPLOY_PHASE=assets
    say '컨테이너에서 실제 사용 가능한 메모리와 저장 공간을 확인하고 실행 자료를 준비합니다.'
    # One container: an advisory resource measurement, then asset preparation.
    compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-assets --measure-resources
    DEPLOY_PHASE=ollama
    say "Ollama를 시작합니다 ($ACCELERATOR)."
    start_ollama
    DEPLOY_PHASE=models
    say "답변·문서 검색 모델을 준비합니다. 설치된 모델은 해시를 확인해 재사용합니다."
    compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-models
    verify_accelerator
    DEPLOY_PHASE=app
    say "화면과 에이전트를 시작합니다."
    compose up -d app
    DEPLOY_PHASE=ready
    wait_ready
    DEPLOY_PHASE=idle
    start_idle_watch
    say "준비 완료: $APP_URL  |  종료: bash stop.sh  |  로그: bash start.sh logs"
    open_browser
    ;;
  stop)
    compose down
    say "종료했습니다. 모델·자료·설정은 보존됩니다."
    ;;
  status)
    compose ps --all
    if command -v curl >/dev/null 2>&1; then curl --noproxy '*' -fsS --max-time 5 "$APP_URL/api/deployment/ready"; printf '\n'; fi
    ;;
  logs) compose logs --tail 150 --follow app ollama ;;
  doctor)
    "${DOCKER[@]}" version
    "${DOCKER[@]}" compose version
    say "설정 확인 완료. 가속 모드=$ACCELERATOR, 접속 주소=$APP_URL"
    compose ps --all
    if command -v curl >/dev/null 2>&1; then
      if ! curl --noproxy '*' -fsS --max-time 5 "$APP_URL/api/deployment/ready"; then
        say "에이전트 연결을 확인할 수 없습니다. 시작 파일 또는 로그를 확인하세요."
        exit 1
      fi
      printf '\n'
    fi
    ;;
esac
