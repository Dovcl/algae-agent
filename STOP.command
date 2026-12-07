#!/usr/bin/env bash
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bash "$ROOT/scripts/launch.sh" stop
result=$?
printf '\nPress Enter to close this window.\n'
read -r _unused
exit "$result"
