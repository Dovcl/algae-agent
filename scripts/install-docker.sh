#!/usr/bin/env bash
# Run only on the destination machine. Never pipe downloaded shell code to sh.
set -euo pipefail

die() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || die "This installer supports Ubuntu and Debian only."
[ -r /etc/os-release ] || die "Cannot determine the Linux distribution. Install Docker manually."

# /etc/os-release is parsed as data too; no source/eval is used.
os_field() { sed -n "s/^$1=//p" /etc/os-release | tr -d '\"' | head -n 1; }
DISTRO="$(os_field ID)"
CODENAME="$(os_field VERSION_CODENAME)"
case "$DISTRO" in ubuntu|debian) ;; *) die "Automatic installation supports Ubuntu/Debian. See https://docs.docker.com/engine/install/ for $DISTRO." ;; esac
case "$CODENAME" in ''|*[!a-z0-9]*) die "Unsupported distribution codename; install Docker manually." ;; esac
SUDO=()
if [ "$(id -u)" -ne 0 ]; then
  command -v sudo >/dev/null 2>&1 || die "sudo is required to install Docker."
  sudo -v
  SUDO=(sudo)
fi
"${SUDO[@]}" apt-get update
"${SUDO[@]}" apt-get install -y ca-certificates curl
"${SUDO[@]}" install -m 0755 -d /etc/apt/keyrings
KEY_FILE="$(mktemp)"
REPO_FILE="$(mktemp)"
trap 'command rm -f "$KEY_FILE" "$REPO_FILE"' EXIT
curl --fail --show-error --silent --location --proto '=https' --tlsv1.2 \
  "https://download.docker.com/linux/$DISTRO/gpg" -o "$KEY_FILE"
"${SUDO[@]}" install -m 0644 "$KEY_FILE" /etc/apt/keyrings/docker.asc
ARCH="$(dpkg --print-architecture)"
printf 'Types: deb\nURIs: https://download.docker.com/linux/%s\nSuites: %s\nComponents: stable\nArchitectures: %s\nSigned-By: /etc/apt/keyrings/docker.asc\n' \
  "$DISTRO" "$CODENAME" "$ARCH" > "$REPO_FILE"
"${SUDO[@]}" install -m 0644 "$REPO_FILE" /etc/apt/sources.list.d/docker.sources
"${SUDO[@]}" apt-get update
"${SUDO[@]}" apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
if command -v systemctl >/dev/null 2>&1; then
  "${SUDO[@]}" systemctl start docker
else
  "${SUDO[@]}" service docker start
fi
printf '\nDocker installation completed. The launcher uses sudo if Docker socket access requires it.\n'
