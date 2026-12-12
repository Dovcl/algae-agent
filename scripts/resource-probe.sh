#!/bin/sh
# Runs inside a short-lived read-only BusyBox container. Keep this file ASCII
# so Windows PowerShell 5.1 can deliver it over stdin. /models is either a read-only
# mount of the existing model volume or an empty, disposable local volume.
set -eu
min_ram=$1
min_disk=$2
images_cached=$3
service_limits=${6:-none}
# Per-service limits cannot be inferred from this auxiliary container's cgroup.
# Reserve 1 GiB for the app; the rest of the profile budget is for Ollama.
if [ "$service_limits" != none ]; then
    printf '%s\n' "$service_limits" | tr ' ' '\n' | awk -F= -v min="$min_ram" '
        NF {
            value=tolower($2); gsub(/"/,"",value)
            if (value=="0") next
            if (value !~ /^[0-9]+([.][0-9]+)?([kmgt]i?b?|b)?$/) exit 24
            unit=value; sub(/^[0-9.]+/,"",unit)
            expn=index("kmgt",substr(unit,1,1)); if (unit=="" || unit=="b") expn=0
            cap=(value+0)*(1024^expn)/1073741824
            floor=($1=="app" ? 1 : min-1)
            if (floor<1) floor=1
            printf "%s LIMIT=%.2fGiB MIN=%dGiB\n",$1,cap,floor
            if (cap<floor) exit 24
        }'
fi
limit=0
used=0
for path in /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory/memory.limit_in_bytes; do
    if [ -r "$path" ]; then
        value=$(cat "$path")
        case "$value" in ''|*[!0-9]*) ;; *) limit=$value ;; esac
        if [ "$limit" != 0 ]; then
            for counter in /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory/memory.usage_in_bytes; do
                if [ -r "$counter" ]; then used=$(cat "$counter"); break; fi
            done
        fi
        break
    fi
done
ram_kib=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
available_kib=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
disk_kib=$(df -Pk / | awk 'END {print $4}')
model_disk_kib=$(df -Pk /models | awk 'END {print $4}')
cache_count=0
base=/models/models/manifests/registry.ollama.ai/library
# A tag's presence alone does not establish a usable cache. Ollama may store
# the upstream manifest as its final blob and an extended local manifest.
model_ready() {
    tag_file="$base/$1"; expected="$2"; blob_dir=/models/models/blobs
    [ "${#expected}" = 64 ] && [ -s "$tag_file" ] || return 1
    manifest="$tag_file"
    if [ "$(sha256sum "$manifest" | cut -d' ' -f1)" != "$expected" ]; then
        grep -Fq "sha256:$expected" "$tag_file" || return 1
        manifest="$blob_dir/sha256-$expected"
        [ -s "$manifest" ] && [ "$(sha256sum "$manifest" | cut -d' ' -f1)" = "$expected" ] || return 1
    fi
    # The verified upstream schema-2 manifests use digest followed by size.
    blobs=$(tr -d '[:space:]' < "$manifest" | tr '}' '\n' | sed -n 's/.*"digest":"sha256:\([0-9a-f]*\)","size":\([0-9]*\)$/\1:\2/p')
    [ -n "$blobs" ] || return 1
    for blob in $blobs; do
        file="$blob_dir/sha256-${blob%:*}"
        [ -f "$file" ] && [ "$(stat -c %s "$file")" = "${blob#*:}" ] || return 1
    done
}
for item in "EXAONE exaone3.5/7.8b 4.77 ${4:-none}" "BGE-M3 bge-m3/latest 1.16 ${5:-none}"; do
    set -- $item
    if model_ready "$2" "$4"; then
        printf '%s CACHE=candidate\n' "$1"
        cache_count=$((cache_count + 1))
    else
        printf '%s DOWNLOAD_ESTIMATE=%sGB\n' "$1" "$3"
    fi
done
if [ "$cache_count:$images_cached" = '2:1' ]; then min_disk=1; fi
awk -v total="$ram_kib" -v capacity="$limit" -v used="$used" -v free="$available_kib" -v disk="$disk_kib" -v models="$model_disk_kib" -v ram_min="$min_ram" -v disk_min="$min_disk" -v cached="$cache_count" '
    BEGIN {
        if (total !~ /^[0-9]+$/ || free !~ /^[0-9]+$/ || disk !~ /^[0-9]+$/ || models !~ /^[0-9]+$/) exit 20
        if (capacity > 0 && capacity / 1024 < total) total=capacity / 1024
        if (capacity > 0 && (capacity - used)/1024 < free) free=(capacity - used)/1024
        if (models + 0 < disk + 0) disk=models
        printf "RAM=%.2fGiB RAM_MIN=%dGiB FREE=%.2fGiB DISK=%.2fGiB DISK_MIN=%dGiB MODEL_CACHE=%d/2\n", total/1048576, ram_min, free/1048576, disk/1048576, disk_min, cached
        if (total / 1048576 < ram_min) exit 21
        if (disk / 1048576 < disk_min) exit 22
        if (free / 1048576 < 1) exit 23
    }'
exit $?
