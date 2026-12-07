#!/usr/bin/env bash
# Serialize START/STOP and idle shutdown. flock is standard on Ubuntu/Debian.
# The mkdir fallback supports macOS without installing another runtime.
LIFECYCLE_MODE=''

acquire_lifecycle_lock() {
  local root="$1" mode="${2:-wait}" attempt=0
  mkdir -p "$root/.runtime"
  LIFECYCLE_DIRECTORY="$root/.runtime/lifecycle.lock.d"
  if command -v flock >/dev/null 2>&1; then
    exec 9>"$root/.runtime/lifecycle.lock"
    if [ "$mode" = try ]; then
      if ! flock -n 9; then exec 9>&-; return 1; fi
    else
      if ! flock -w 60 9; then
        exec 9>&-
        printf '[ERROR] Another start/stop operation is still running. Try again after it finishes.\n' >&2
        return 1
      fi
    fi
    LIFECYCLE_MODE=flock
  else
    while ! mkdir "$LIFECYCLE_DIRECTORY" 2>/dev/null; do
      [ "$mode" != try ] || return 1
      attempt=$((attempt + 1))
      if [ "$attempt" -ge 60 ]; then
        printf '[ERROR] Lifecycle lock is busy: %s. If no launcher/watchdog is running, remove this stale lock directory and retry.\n' "$LIFECYCLE_DIRECTORY" >&2
        return 1
      fi
      sleep 1
    done
    LIFECYCLE_MODE=mkdir
  fi
}

release_lifecycle_lock() {
  if [ "$LIFECYCLE_MODE" = flock ]; then
    flock -u 9 || true
    exec 9>&-
  elif [ "$LIFECYCLE_MODE" = mkdir ]; then
    rmdir "$LIFECYCLE_DIRECTORY" 2>/dev/null || true
  fi
  LIFECYCLE_MODE=''
}
