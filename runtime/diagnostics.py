"""Read-only startup resource observations; recommendations never block startup.

Linux interfaces: docs.kernel.org/admin-guide/cgroup-v2.html and the cgroup-v1
memory documentation. Visible ancestor limits also constrain child cgroups.
Only the app container's filesystems and cgroups can be measured here; a separate
Ollama container/volume may have different limits and storage.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys


GIB = 1024 ** 3
RECOMMENDED_DOCKER_BYTES = 16 * GIB
# A nominal 16 GiB VM exposes slightly less after kernel/device reservations.
LOW_MEMORY_WARNING_BYTES = 15 * GIB


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def _integer(value: str | None) -> int | None:
    if value is None or not re.fullmatch(r"[0-9]+", value):
        return None
    return int(value)


def _minimum(values):
    known = [value for value in values if value is not None]
    return min(known) if known else None


def _unescape_mount(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def _cgroup_scopes(proc_root: Path, cgroup_root: Path):
    """Locate membership through mount roots, including cgroup namespaces.

    Standard Docker mount paths are a fallback when mountinfo cannot be read.
    Each scope is (version, memory/cpu controller set, leaf, visible mount root).
    """
    memberships = []
    for line in (_read(proc_root / "self/cgroup") or "").splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3 and fields[2].startswith("/"):
            memberships.append((2 if not fields[1] else 1,
                                set(fields[1].split(",")) if fields[1] else {"memory", "cpu"},
                                fields[2]))
    mounts = []
    for line in (_read(proc_root / "self/mountinfo") or "").splitlines():
        before, separator, after = line.partition(" - ")
        left, right = before.split(), after.split()
        if not separator or len(left) < 5 or len(right) < 3:
            continue
        if right[0] in ("cgroup", "cgroup2"):
            mounts.append((2 if right[0] == "cgroup2" else 1,
                           set(right[2].split(",")), _unescape_mount(left[3]),
                           Path(_unescape_mount(left[4]))))
    scopes = []
    for version, controllers, membership in memberships:
        relevant = controllers & {"memory", "cpu"}
        if not relevant:
            continue
        for mounted_version, mounted_controllers, mounted_root, mountpoint in mounts:
            if mounted_version != version:
                continue
            selected = relevant if version == 2 else relevant & mounted_controllers
            if not selected:
                continue
            # Namespace-relative membership '/' addresses the mounted root.
            if membership == "/":
                relative = ""
            elif mounted_root == "/":
                relative = membership.lstrip("/")
            elif membership == mounted_root:
                relative = ""
            elif membership.startswith(mounted_root.rstrip("/") + "/"):
                relative = membership[len(mounted_root):].lstrip("/")
            else:
                continue
            if ".." in Path(relative).parts:
                continue
            scopes.append((version, selected, mountpoint / relative, mountpoint))
        if not any(scope[0] == version and scope[1] & relevant for scope in scopes):
            for controller in sorted(relevant):
                mountpoint = cgroup_root if version == 2 else cgroup_root / controller
                relative = membership.lstrip("/")
                if ".." not in Path(relative).parts:
                    scopes.append((version, {controller}, mountpoint / relative, mountpoint))
    if not scopes:
        if _read(cgroup_root / "memory.max") is not None:
            scopes.append((2, {"memory", "cpu"}, cgroup_root, cgroup_root))
        elif _read(cgroup_root / "memory/memory.limit_in_bytes") is not None:
            scopes.append((1, {"memory"}, cgroup_root / "memory", cgroup_root / "memory"))
            scopes.append((1, {"cpu"}, cgroup_root / "cpu", cgroup_root / "cpu"))
    return scopes


def _ancestors(leaf: Path, mountpoint: Path):
    current = leaf
    while current == mountpoint or mountpoint in current.parents:
        yield current
        if current == mountpoint:
            break
        current = current.parent


def _memory_and_quota(proc_root: Path, cgroup_root: Path):
    levels, quotas, versions, seen = [], [], set(), set()
    for version, controllers, leaf, mountpoint in _cgroup_scopes(proc_root, cgroup_root):
        for directory in _ancestors(leaf, mountpoint):
            if "memory" in controllers and (directory, "memory") not in seen:
                seen.add((directory, "memory"))
                limit_text = _read(directory / ("memory.max" if version == 2 else "memory.limit_in_bytes"))
                current = _integer(_read(directory / ("memory.current" if version == 2 else "memory.usage_in_bytes")))
                limit = _integer(limit_text)
                unlimited = limit_text == "max" or (version == 1 and limit is not None and limit >= 1 << 60)
                if unlimited:
                    limit = None
                # At a cgroup hierarchy's root the memory controller can have
                # no limit files; retain only observations or the leaf itself.
                if limit_text is not None or current is not None or directory == leaf:
                    versions.add(version)
                    levels.append({"path": str(directory), "version": version,
                                   "limit_bytes": limit, "current_bytes": current,
                                   "unlimited": unlimited,
                                   "available_bytes": max(0, limit - current)
                                   if limit is not None and current is not None else None})
            if "cpu" in controllers and (directory, "cpu") not in seen:
                seen.add((directory, "cpu"))
                if version == 2:
                    pieces = (_read(directory / "cpu.max") or "").split()
                    quota = _integer(pieces[0]) if len(pieces) == 2 else None
                    period = _integer(pieces[1]) if len(pieces) == 2 else None
                else:
                    quota = _integer(_read(directory / "cpu.cfs_quota_us"))
                    period = _integer(_read(directory / "cpu.cfs_period_us"))
                if quota is not None and period and quota > 0:
                    quotas.append(quota / period)
    return levels, sorted(versions), min(quotas) if quotas else None


def collect_resources(*, proc_root: Path = Path("/proc"),
                      cgroup_root: Path = Path("/sys/fs/cgroup"),
                      disk_paths=("/opt/resources", "/")) -> dict:
    """Return measured bytes/CPU quotas; None means unavailable, never zero."""
    meminfo = {}
    for line in (_read(proc_root / "meminfo") or "").splitlines():
        match = re.fullmatch(r"(MemTotal|MemAvailable):\s*([0-9]+)\s+kB", line)
        if match:
            meminfo[match[1]] = int(match[2]) * 1024
    levels, versions, quota = _memory_and_quota(proc_root, cgroup_root)
    proc_total, proc_available = meminfo.get("MemTotal"), meminfo.get("MemAvailable")
    limit = _minimum(level["limit_bytes"] for level in levels)
    headroom = _minimum(level["available_bytes"] for level in levels)
    capacity = _minimum((proc_total, limit))
    available = _minimum((proc_available, headroom, capacity))
    incomplete_available = proc_available is None or any(
        (level["limit_bytes"] is not None and level["current_bytes"] is None)
        or (level["limit_bytes"] is None and not level["unlimited"])
        for level in levels)
    memory = {"proc_total_bytes": proc_total, "proc_available_bytes": proc_available,
              "cgroup_versions": versions, "cgroup_limit_bytes": limit,
              "cgroup_available_bytes": headroom, "cgroup_levels": levels,
              "effective_capacity_bytes": capacity, "effective_available_bytes": available,
              "available_is_upper_bound": incomplete_available,
              "scope": "app_container_and_visible_linux_vm"}
    try:
        affinity = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        affinity = None
    logical = os.cpu_count()
    cpu = {"logical_count": logical, "affinity_count": affinity,
           "quota_cores": quota, "effective_cores": _minimum((logical, affinity, quota))}
    disks = []
    for value in disk_paths:
        path = os.fspath(value)
        observation = {"path": path, "total_bytes": None, "available_bytes": None,
                       "read_only": None, "writable": None, "status": "unknown"}
        try:
            stats = os.statvfs(path)
            read_only = bool(stats.f_flag & getattr(os, "ST_RDONLY", 1))
            observation.update(total_bytes=stats.f_blocks * stats.f_frsize,
                               available_bytes=stats.f_bavail * stats.f_frsize,
                               read_only=read_only, writable=not read_only and os.access(path, os.W_OK),
                               status="measured")
        except OSError:
            pass
        disks.append(observation)
    warnings = []
    if capacity is None:
        warnings.append("메모리 용량을 확인하지 못했습니다. Docker/WSL 메모리 설정을 확인하세요.")
    elif capacity < LOW_MEMORY_WARNING_BYTES:
        warnings.append("앱 컨테이너에서 보이는 메모리가 Docker 권장 할당량 16 GiB보다 작습니다. 다른 프로그램을 닫고 Docker/WSL 메모리 할당을 확인하세요.")
    if incomplete_available:
        warnings.append("일부 메모리 사용량/제한을 읽지 못했습니다. 표시한 사용 가능 메모리는 확인된 값의 상한입니다.")
    for disk in disks:
        if disk["status"] == "unknown":
            warnings.append(f"{disk['path']} 파일시스템 정보를 읽지 못했습니다.")
        elif disk["writable"] is False:
            warnings.append(f"{disk['path']} 쓰기 권한 또는 읽기 전용 마운트 설정을 확인하세요.")
        elif disk["available_bytes"] == 0:
            warnings.append(f"{disk['path']} 파일시스템의 쓰기 가능 여유 공간이 없습니다.")
    return {"schema_version": 1, "memory": memory, "cpu": cpu, "filesystems": disks,
            "recommendation": {"estimated": True, "host_ram_gb": 32,
                               "docker_memory_bytes": RECOMMENDED_DOCKER_BYTES},
            "warnings": warnings,
            "limitations": ["Linux 메모리는 Docker/WSL VM 기준일 수 있으며 실제 PC RAM과 다릅니다.",
                            "앱 컨테이너의 제한과 저장공간을 측정했습니다. 별도 Ollama 컨테이너의 메모리 제한과 모델 볼륨 여유 공간은 측정하지 않았습니다.",
                            "cgroup 잔여량은 제한−현재 사용량이며 캐시 회수 가능량을 더하지 않은 보수적 값입니다.",
                            "권장 사양은 실측 최소 사양이 아닙니다. 약 6 GB 모델 가중치 외에 32k 문맥과 실행 메모리가 추가로 필요합니다."]}


def _size(value):
    return "확인 불가" if value is None else f"{value / GIB:.1f} GiB"


def print_resources(report, *, stream=None):
    stream = stream or sys.stdout
    memory, cpu = report["memory"], report["cpu"]
    print("[환경 확인] PC RAM 32 GB / Docker 메모리 16 GiB 이상 권장 (추정치, 미달해도 계속 진행)", file=stream)
    print(f"[메모리] Linux/VM 전체 {_size(memory['proc_total_bytes'])}, 사용 가능 {_size(memory['proc_available_bytes'])}", file=stream)
    available_label = "사용 가능 상한" if memory["available_is_upper_bound"] else "사용 가능 추정"
    print(f"[메모리] 앱의 유효 용량 {_size(memory['effective_capacity_bytes'])}, {available_label} {_size(memory['effective_available_bytes'])} (cgroup 제한 반영)", file=stream)
    cores = "확인 불가" if cpu["effective_cores"] is None else f"{cpu['effective_cores']:g}"
    print(f"[CPU] 사용 가능한 논리 코어/할당량: {cores}", file=stream)
    for disk in report["filesystems"]:
        writable = "확인 불가" if disk["writable"] is None else "가능" if disk["writable"] else "불가"
        print(f"[저장공간] {disk['path']}: 여유 {_size(disk['available_bytes'])}, 쓰기 {writable}", file=stream)
    print("[안내] 실제 PC RAM과 Ollama의 별도 메모리 제한/모델 볼륨 여유 공간은 이 검사로 확인되지 않습니다.", file=stream)
    print("[안내] 약 6 GB 모델 가중치 외에 32k 문맥과 실행 메모리가 필요합니다. 메모리 사용량은 요청에 따라 달라집니다.", file=stream)
    for warning in report["warnings"]:
        print(f"[WARN] {warning}", file=stream)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read-only deployment resource diagnostics")
    commands = parser.add_subparsers(dest="command", required=True)
    resources = commands.add_parser("resources", help="Inspect app container memory, CPU and filesystems")
    resources.add_argument("--json", action="store_true", help="Print exact byte values as JSON")
    args = parser.parse_args(argv)
    report = collect_resources()
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print_resources(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
