#!/usr/bin/env bash
# Detached host-side monitor; containers never receive the Docker socket.
set -euo pipefail
ROOT="$1"
DOCKER_BIN="$2"
APP_ID="$3"
OLLAMA_ID="$4"
INSTANCE="$5"
READY_FILE="${6:-}"
if [ -n "${7:-}" ]; then export DOCKER_CONTEXT="$7"; fi
case "$APP_ID:$OLLAMA_ID:$INSTANCE" in *[!a-f0-9:]*|'') exit 1 ;; esac
[ "${#APP_ID}" -eq 64 ] && [ "${#OLLAMA_ID}" -eq 64 ] && [ "${#INSTANCE}" -eq 32 ] || exit 1
source "$ROOT/scripts/lifecycle.sh"
trap release_lifecycle_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

snapshot() {
  "$DOCKER_BIN" inspect --format '{{.State.StartedAt}}|{{.State.Running}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}' "$1"
}

# Keep monitoring the captured boot of each container, never a replacement.
app_started='' ollama_started='' project='' owned_claim=0
printf '[Algae Agent] Idle monitor started for instance %s.\n' "$INSTANCE"
if [ -n "$READY_FILE" ]; then printf 'ready\n' > "$READY_FILE"; fi
while true; do
  if ! acquire_lifecycle_lock "$ROOT" try; then sleep 15; continue; fi
  if ! app_state="$(snapshot "$APP_ID")" || ! ollama_state="$(snapshot "$OLLAMA_ID")"; then
    printf '[Algae Agent] A captured container is unavailable; monitor ended.\n'
    exit 0
  fi
  IFS='|' read -r current_app_started app_running app_project app_service <<< "$app_state"
  IFS='|' read -r current_ollama_started ollama_running ollama_project ollama_service <<< "$ollama_state"
  if [ "$app_service" != app ] || [ "$ollama_service" != ollama ] || [ -z "$app_project" ] || [ "$app_project" != "$ollama_project" ]; then
    printf '[ERROR] Container identity mismatch; no containers stopped.\n'
    exit 1
  fi
  if [ -z "$app_started" ]; then
    app_started="$current_app_started" ollama_started="$current_ollama_started" project="$app_project"
  fi
  if [ "$app_started" != "$current_app_started" ] || [ "$ollama_started" != "$current_ollama_started" ] || [ "$project" != "$app_project" ]; then
    printf '[Algae Agent] A container was restarted; old monitor ended.\n'
    exit 0
  fi
  if [ "$owned_claim" -eq 0 ]; then
    [ "$app_running" = true ] && [ "$ollama_running" = true ] || exit 0
    probe_exit=0
    "$DOCKER_BIN" exec "$APP_ID" python /opt/deploy/idle.py probe --instance "$INSTANCE" || probe_exit=$?
    case "$probe_exit" in
      10) owned_claim=1 ;;
      20|21) exit 0 ;;
      0) ;;
      *) printf '[WARNING] Idle check failed (%s); shutdown deferred.\n' "$probe_exit" ;;
    esac
  fi
  if [ "$owned_claim" -eq 1 ]; then
    # START/STOP uses the same lifecycle lock. Confirm the app generation just
    # before stopping; a previous partial stop may already have ended the app.
    if [ "$app_running" = true ]; then
      confirm_exit=0
      "$DOCKER_BIN" exec "$APP_ID" python /opt/deploy/idle.py confirm --instance "$INSTANCE" || confirm_exit=$?
      if [ "$confirm_exit" -eq 20 ] || [ "$confirm_exit" -eq 21 ]; then exit 0; fi
      if [ "$confirm_exit" -ne 10 ]; then
        printf '[WARNING] Shutdown confirmation failed; retrying later.\n'
        release_lifecycle_lock
        sleep 15
        continue
      fi
    fi
    if "$DOCKER_BIN" stop --time 30 "$APP_ID" "$OLLAMA_ID"; then
      printf '[Algae Agent] Idle timeout reached. App and Ollama stopped. Run START to resume.\n'
      exit 0
    fi
    printf '[WARNING] Could not finish stopping the deployment; retrying.\n'
  fi
  release_lifecycle_lock
  sleep 15
done
