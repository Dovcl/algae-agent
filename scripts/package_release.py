#!/usr/bin/env python3
"""Build release ZIPs from an explicit allowlist; never package .env or logs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
from bootstrap import load_manifest, safe_relative, sha256, verify_resources

ROOT_FILES = (
    "README.md", "CHANGELOG.md", "NOTICE.md", "SOURCE_MANIFEST.json", "Dockerfile", "VERSION",
    "compose.yaml", "compose.gpu.yaml", "requirements-agent.txt", ".env.example",
    ".gitignore", ".dockerignore", ".gitattributes", "START.bat", "STOP.bat",
    "START.command", "STOP.command", "REMOVE.command", "REMOVE.bat", "start.sh", "stop.sh", "certificates/.gitkeep",
    "ALGENT.app/Contents/Info.plist", "ALGENT.app/Contents/MacOS/ALGENT", "ALGENT.app/Contents/Resources/ALGENT.icns",
)
SOURCE_DIRS = ("assets", "config", "runtime", "scripts", "docs", "tests", ".github")


def source_files(root: Path = ROOT) -> list[Path]:
    paths = [root / name for name in ROOT_FILES]
    for name in SOURCE_DIRS:
        paths.extend(p for p in (root / name).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"})
    manifest = json.loads((root / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if entry["destination"].startswith("vendor/"):
            path = root / safe_relative(entry["destination"])
            if sha256(path) != entry["deployed_sha256"]:
                raise ValueError(f"Snapshot changed since export: {entry['destination']}")
            paths.append(path)
    for name in ("ALGENT.exe", "STOP.exe"):
        if (root / name).is_file():
            paths.append(root / name)
    for path in paths:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Missing/unsafe release file: {path.name}")
        if path.name == ".env" or path.suffix in {".pem", ".key", ".log"}:
            raise ValueError(f"Private file cannot be packaged: {path.name}")
    return sorted(set(paths))


def write_zip(target: Path, entries: list[tuple[Path, str]]) -> None:
    temporary = target.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path, name in entries:
                # Fixed archive timestamp, source-independent executable modes.
                info = zipfile.ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                mode = 0o755 if path.suffix in {".sh", ".command"} or path.parent.name == "MacOS" else 0o644
                info.external_attr = (stat.S_IFREG | mode) << 16
                archive.writestr(info, path.read_bytes())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    target.with_suffix(target.suffix + ".sha256").write_text(f"{sha256(target)}  {target.name}\n", encoding="utf-8")
    print(f"Created {target.name}: {target.stat().st_size / 1024**2:.2f} MiB")


CPU_ARCHIVE = "ALGENT-ollama-cpu-linux-amd64.tar.gz"


def verified_cpu_archive(root: Path) -> Path:
    manifest = (root / "config/cpu-image.sha256").read_text(encoding="ascii").splitlines()
    archive = root / "dist" / CPU_ARCHIVE
    if not archive.is_file() or archive.is_symlink():
        raise ValueError("Build the CPU archive with scripts/package_cpu_image.py or select --online-only.")
    if not manifest or manifest[0].split() != [sha256(archive), CPU_ARCHIVE]:
        raise ValueError("CPU archive differs from the reviewed config/cpu-image.sha256.")
    return archive


def package(source_only: bool = False, online_only: bool = False) -> None:
    files = source_files()
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    cpu = None if source_only or online_only else verified_cpu_archive(ROOT)
    entries = [(p, "ALGENT/" + p.relative_to(ROOT).as_posix()) for p in files]
    # Keep resources directory in source-only archives for Compose bind mounts.
    keep = ROOT / "resources/.gitkeep"
    if not keep.exists():
        keep.parent.mkdir(exist_ok=True)
        keep.write_text("", encoding="utf-8")
    entries.append((keep, "ALGENT/resources/.gitkeep"))
    write_zip(output / "ALGENT-source.zip", entries)
    if source_only:
        return
    errors = verify_resources(ROOT / "resources", ROOT / "config")
    if errors:
        raise ValueError("Cannot package invalid resources: " + "; ".join(errors[:5]))
    resource_entries = [(ROOT / "resources" / safe_relative(e["path"]), e["path"])
                        for e in load_manifest(ROOT / "config")["files"]]
    resource_entries.append((ROOT / "config/resources-manifest.json", "manifest.json"))
    write_zip(output / "ALGENT-resources.zip", resource_entries)
    portable = entries + [(p, "ALGENT/resources/" + name) for p, name in resource_entries]
    write_zip(output / "ALGENT-portable-online.zip", portable)
    if cpu:
        write_zip(output / "ALGENT-portable.zip", portable + [(cpu, "ALGENT/" + CPU_ARCHIVE)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument("--source-only", action="store_true", help="Package source/launchers without local runtime assets")
    outputs.add_argument("--online-only", action="store_true", help="Package without the optional CPU image for online installation")
    args = parser.parse_args()
    try:
        package(args.source_only, args.online_only)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Release packaging failed: {exc}\n")
