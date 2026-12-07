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
DEPLOY_PHASE=initialize
CURRENT_START_LOG=''
CURRENT_BUILD_LOG=''
CURRENT_COMMAND_LOG=''
CURRENT_FAILURE_LOG=''
ATTEMPT_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
trap release_lifecycle_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

say() { printf '\n[Algae Agent] %s\n' "$*"; }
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
case "$ACTION" in start|stop|status|logs|doctor) ;; *) die "Usage: bash start.sh [start|stop|status|logs|doctor]" ;; esac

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
    [ -f "$ROOT/.env.example" ] || die "Missing .env.example. Extract the complete distribution first."
    cp "$ROOT/.env.example" "$ROOT/.env"
    chmod 600 "$ROOT/.env"
    say "Created .env from .env.example. Existing settings are preserved on subsequent starts."
  fi
  ACCELERATOR="$(read_setting ACCELERATOR cpu)"
  NVIDIA_DEVICE_ID="$(read_setting NVIDIA_DEVICE_ID 0)"
  APP_PORT="$(read_setting APP_PORT 8100)"
  STARTUP_TIMEOUT="$(read_setting STARTUP_TIMEOUT 900)"
  IDLE_SHUTDOWN_MINUTES="$(read_setting IDLE_SHUTDOWN_MINUTES 30)"
  case "$ACCELERATOR" in cpu|nvidia) ;; *) die "ACCELERATOR in .env must be cpu or nvidia." ;; esac
  case "$APP_PORT" in ''|*[!0-9]*) die "APP_PORT in .env must be a decimal port number." ;; esac
  case "$STARTUP_TIMEOUT" in ''|*[!0-9]*) die "STARTUP_TIMEOUT in .env must be seconds (decimal integer)." ;; esac
  case "$IDLE_SHUTDOWN_MINUTES" in ''|*[!0-9]*) die "IDLE_SHUTDOWN_MINUTES must be an integer from 0 to 10080." ;; esac
  [ "${#IDLE_SHUTDOWN_MINUTES}" -le 5 ] || die "IDLE_SHUTDOWN_MINUTES must be 0..10080."
  IDLE_SHUTDOWN_MINUTES=$((10#$IDLE_SHUTDOWN_MINUTES))
  [ "$IDLE_SHUTDOWN_MINUTES" -le 10080 ] || die "IDLE_SHUTDOWN_MINUTES must be 0..10080."
  # Avoid shell octal interpretation and arithmetic overflow on malformed input.
  [ "${#APP_PORT}" -le 5 ] || die "APP_PORT must be 1..65535."
  [ "${#STARTUP_TIMEOUT}" -le 5 ] || die "STARTUP_TIMEOUT must be 1..86400."
  APP_PORT=$((10#$APP_PORT))
  STARTUP_TIMEOUT=$((10#$STARTUP_TIMEOUT))
  [ "$APP_PORT" -ge 1 ] && [ "$APP_PORT" -le 65535 ] || die "APP_PORT must be 1..65535."
  [ "$STARTUP_TIMEOUT" -ge 1 ] && [ "$STARTUP_TIMEOUT" -le 86400 ] || die "STARTUP_TIMEOUT must be 1..86400."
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
    [ "$ACTION" = start ] || die "Docker is not installed. Run START first."
    case "$OS" in
      Linux)
        say "Installing Docker Engine and Compose from Docker's official apt repository. Administrator access is required."
        bash "$ROOT/scripts/install-docker.sh"
        ;;
      Darwin)
        if command -v brew >/dev/null 2>&1; then
          say "Installing Docker Desktop with Homebrew. Complete any macOS administrator prompts."
          brew install --cask docker-desktop
        else
          open 'https://docs.docker.com/desktop/setup/install/mac-install/'
          die "Install Docker Desktop from the opened official page, open Docker once, then double-click START.command again."
        fi
        ;;
      *) die "Unsupported host OS: $OS. Windows users should run START.bat." ;;
    esac
    docker_available || die "Docker installation did not put docker on PATH. Reopen this launcher after installation completes."
  fi
  if ! docker info >/dev/null 2>&1; then
    if [ "$OS" = Darwin ] && [ "$ACTION" = start ]; then
      say "Starting Docker Desktop. Finish first-run setup if prompted."
      open -a Docker
      local attempt=0
      while ! docker info >/dev/null 2>&1; do
        attempt=$((attempt + 1))
        [ "$attempt" -le 120 ] || die "Docker Desktop did not become ready in 240 seconds. Complete setup and run START again."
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
        say "Checking Docker with administrator access (no Docker socket permissions are changed)."
        sudo -v
        DOCKER=(sudo docker)
        if ! "${DOCKER[@]}" info >/dev/null 2>&1 && [ "$ACTION" = start ]; then
          if command -v systemctl >/dev/null 2>&1; then sudo systemctl start docker; else sudo service docker start; fi
        fi
      fi
    fi
  fi
  "${DOCKER[@]}" info >/dev/null 2>&1 || die "Docker daemon is unavailable. Start Docker Desktop/Engine, then run this command again."
  "${DOCKER[@]}" compose version >/dev/null 2>&1 || die "Docker Compose v2 plugin is missing. Install Docker Desktop or docker-compose-plugin."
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
    [ "$OS" != Darwin ] || die "NVIDIA mode is unavailable in Docker Desktop on macOS. Set ACCELERATOR=cpu."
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
  say "Full build log: $build_log"
  # BuildKit sends progress and the first pip error to stderr. Preserve both
  # streams and the Docker exit code, even though tee is the last command.
  if compose --progress plain build app 2>&1 | tee "$build_log"; then
    pipeline_status=("${PIPESTATUS[@]}")
  else
    pipeline_status=("${PIPESTATUS[@]}")
  fi
  if [ "${pipeline_status[0]}" -ne 0 ]; then
    printf '\n[ERROR] Docker build failed (exit %s). Full build log: %s\n' "${pipeline_status[0]}" "$build_log" >&2
    return "${pipeline_status[0]}"
  fi
  if [ "${pipeline_status[1]}" -ne 0 ]; then
    printf '\n[ERROR] Could not save the complete build log: %s\n' "$build_log" >&2
    return "${pipeline_status[1]}"
  fi
}

ensure_curl() {
  command -v curl >/dev/null 2>&1 && return
  if [ "$OS" = Linux ] && command -v apt-get >/dev/null 2>&1; then
    say "Installing curl for local readiness checks."
    if [ "$(id -u)" -eq 0 ]; then
      apt-get update
      apt-get install -y curl
    elif command -v sudo >/dev/null 2>&1; then
      sudo apt-get update
      sudo apt-get install -y curl
    fi
  fi
  command -v curl >/dev/null 2>&1 || die "curl is required. Install curl using your OS package manager, then run START again."
}

wait_ready() {
  command -v curl >/dev/null 2>&1 || die "curl is required for readiness checks. Install curl and run START again."
  local deadline=$((SECONDS + STARTUP_TIMEOUT))
  local app_id activated=0
  app_id="$(compose ps -q app)"
  say "Waiting for agent readiness: $APP_URL (maximum ${STARTUP_TIMEOUT}s)."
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
  die "Agent readiness timed out. Run bash start.sh logs, resolve the reported problem, then start again."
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
  [ "$IDLE_SHUTDOWN_MINUTES" -ne 0 ] || { say 'Automatic idle shutdown is disabled.'; return; }
  local app_id ollama_id instance docker_bin log_file ready_file docker_context='' attempt=0
  app_id="$(compose ps -q app)"
  ollama_id="$(compose ps -q ollama)"
  instance="$("${DOCKER[@]}" exec "$app_id" python /opt/deploy/idle.py instance)"
  case "$app_id:$ollama_id:$instance" in *[!a-f0-9:]*|'') die 'Invalid idle monitor identity returned by Docker.' ;; esac
  [ "${#app_id}" -eq 64 ] && [ "${#ollama_id}" -eq 64 ] && [ "${#instance}" -eq 32 ] || die 'Could not identify containers for automatic idle shutdown.'
  docker_bin="$(command -v docker)"
  if [ -z "${DOCKER_HOST:-}" ] || [ "${DOCKER[0]}" = sudo ]; then
    docker_context="$("${DOCKER[@]}" context show)"
    [ -n "$docker_context" ] || die 'Could not capture the Docker context for automatic shutdown.'
  fi
  log_file="$ROOT/.runtime/idle-watch-$instance.log"
  ready_file="$ROOT/.runtime/idle-watch-ready-$instance-$$"
  touch "$log_file"
  chmod 600 "$log_file"
  # Detach before releasing the parent lock. Do not inherit its flock fd.
  # When sudo Docker is required, launch the whole monitor while credentials
  # are fresh, so its stop operation does not need a password 30 minutes later.
  if [ "${DOCKER[0]}" = sudo ]; then
    sudo -n true || die 'Administrator credentials expired before the idle monitor could start. Run START again.'
    (LIFECYCLE_MODE=''; exec 9>&-; sudo -n nohup bash "$ROOT/scripts/idle-watch.sh" "$ROOT" "$docker_bin" "$app_id" "$ollama_id" "$instance" "$ready_file" "$docker_context" </dev/null >>"$log_file" 2>&1 &)
  else
    (LIFECYCLE_MODE=''; exec 9>&-; nohup bash "$ROOT/scripts/idle-watch.sh" "$ROOT" "$docker_bin" "$app_id" "$ollama_id" "$instance" "$ready_file" "$docker_context" </dev/null >>"$log_file" 2>&1 &)
  fi
  while [ ! -f "$ready_file" ]; do
    attempt=$((attempt + 1))
    [ "$attempt" -le 10 ] || die "Idle monitor did not start. See $log_file and run START again."
    sleep 1
  done
  rm -f "$ready_file"
  say "Automatic shutdown after $IDLE_SHUTDOWN_MINUTES idle minutes. Monitor log: $log_file"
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
if [ "$ACTION" = start ]; then DEPLOY_PHASE=host; requirements_intro; fi
if [ "$ACTION" = start ] || [ "$ACTION" = stop ]; then acquire_lifecycle_lock "$ROOT" wait; fi
DEPLOY_PHASE=docker
ensure_docker
if [ "$ACTION" = start ]; then requirements_docker; fi
configure_compose
case "$ACTION" in
  start)
    ensure_curl
    DEPLOY_PHASE=build
    say "Building the isolated UI and agent environment. First installation can take a long time."
    build_app
    DEPLOY_PHASE=assets
    say '컨테이너에서 실제 사용 가능한 메모리와 저장 공간을 확인하고 실행 자료를 준비합니다.'
    # One container: an advisory resource measurement, then asset preparation.
    compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-assets --measure-resources
    DEPLOY_PHASE=ollama
    say "Starting Ollama ($ACCELERATOR)."
    compose up -d ollama
    DEPLOY_PHASE=models
    say "Preparing language and embedding models. First start downloads model files."
    compose run --rm --no-deps app python /opt/deploy/bootstrap.py prepare-models
    DEPLOY_PHASE=app
    say "Starting the UI and agent."
    compose up -d app
    DEPLOY_PHASE=ready
    wait_ready
    DEPLOY_PHASE=idle
    start_idle_watch
    say "Ready: $APP_URL  |  Stop: bash stop.sh  |  Logs: bash start.sh logs"
    open_browser
    ;;
  stop)
    compose down
    say "Stopped this deployment. Downloaded models, resources, and configuration are preserved."
    ;;
  status)
    compose ps --all
    if command -v curl >/dev/null 2>&1; then curl --noproxy '*' -fsS --max-time 5 "$APP_URL/api/deployment/ready"; printf '\n'; fi
    ;;
  logs) compose logs --tail 150 --follow app ollama ;;
  doctor)
    "${DOCKER[@]}" version
    "${DOCKER[@]}" compose version
    say "Configuration valid. Accelerator=$ACCELERATOR; browser address=$APP_URL"
    compose ps --all
    if command -v curl >/dev/null 2>&1; then
      if ! curl --noproxy '*' -fsS --max-time 5 "$APP_URL/api/deployment/ready"; then
        say "Readiness endpoint is unavailable; start the deployment or inspect logs."
        exit 1
      fi
      printf '\n'
    fi
    ;;
esac
