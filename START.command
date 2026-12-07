#!/usr/bin/env bash
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bash "$ROOT/scripts/launch.sh" start
result=$?
if [ "$result" -ne 0 ]; then
  printf '\nStart failed. Press Enter to close this window.\n'
  read -r _unused
fi
exit "$result"
