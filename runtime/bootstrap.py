"""Deployment preparation. Standard library only; never executes downloaded code."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

CONFIG = Path(os.environ.get("ALGAE_DEPLOY_CONFIG", Path(__file__).resolve().parents[1] / "config"))
RESOURCES = Path(os.environ.get("ALGAE_RESOURCE_ROOT", Path(__file__).resolve().parents[1] / "resources"))
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_relative(name: str) -> Path:
    path = PurePosixPath(name)
    if not name or "\\" in name or ":" in name or path.is_absolute() or any(p in ("", ".", "..") for p in name.split("/")):
        raise ValueError(f"Unsafe resource path: {name!r}")
    return Path(*path.parts)


def load_manifest(config: Path = CONFIG) -> dict:
    manifest = json.loads((config / "resources-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or not manifest.get("files"):
        raise ValueError("Missing/unsupported resource manifest; run export_sources.py first.")
    seen = set()
    for entry in manifest["files"]:
        safe_relative(entry["path"])
        if entry["path"] in seen or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]):
            raise ValueError("Duplicate resource or invalid SHA256 in manifest")
        if type(entry["size"]) is not int or entry["size"] < 0:
            raise ValueError("Invalid resource size")
        seen.add(entry["path"])
    return manifest


def verify_resources(root: Path = RESOURCES, config: Path = CONFIG) -> list[str]:
    errors = []
    for entry in load_manifest(config)["files"]:
        path = root / safe_relative(entry["path"])
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            errors.append(f"unsafe: {entry['path']}")
        elif not path.is_file():
            errors.append(f"missing: {entry['path']}")
        elif path.stat().st_size != entry["size"] or sha256(path) != entry["sha256"]:
            errors.append(f"changed: {entry['path']}")
    return errors


def extract_verified(archive: Path, destination: Path, config: Path = CONFIG) -> None:
    entries = {entry["path"]: entry for entry in load_manifest(config)["files"]}
    seen = set()
    with zipfile.ZipFile(archive) as zipped:
        for item in zipped.infolist():
            # Archives contain only files at resource-root-relative paths, no extra prefix.
            relative = safe_relative(item.filename)
            mode = item.external_attr >> 16
            if stat.S_ISLNK(mode) or item.is_dir() or item.filename in seen:
                raise ValueError(f"Unexpected archive entry: {item.filename}")
            seen.add(item.filename)
            if item.filename == "manifest.json":
                if item.file_size > 2 * 1024 * 1024:
                    raise ValueError("Oversized manifest")
                continue  # Trust only the manifest shipped with the framework.
            expected = entries.get(item.filename)
            if expected is None or item.file_size != expected["size"]:
                raise ValueError(f"Unexpected resource/size: {item.filename}")
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(item) as source, target.open("wb") as sink:
                shutil.copyfileobj(source, sink, length=1024 * 1024)
    errors = verify_resources(destination, config)
    if errors:
        raise ValueError("Resource archive validation failed: " + "; ".join(errors[:5]))


def download_archive(url: str, target: Path) -> None:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("Resource download URL must use HTTPS")
    with urllib.request.urlopen(url, timeout=120) as source, target.open("wb") as sink:
        if urllib.parse.urlsplit(source.url).scheme != "https":
            raise ValueError("Refusing non-HTTPS redirect")
        size = 0
        while block := source.read(1024 * 1024):
            size += len(block)
            if size > MAX_ARCHIVE_BYTES:
                raise ValueError("Resource archive exceeds 1 GiB limit")
            sink.write(block)


def prepare_assets(root: Path = RESOURCES, config: Path = CONFIG) -> None:
    errors = verify_resources(root, config)
    if not errors:
        print("설치 자료 확인 완료 · 모든 SHA-256이 일치합니다.", flush=True)
        return
    if any(not e.startswith("missing:") for e in errors):
        raise ValueError("Existing resources changed; back up/restore them before retrying: " + "; ".join(errors[:5]))
    settings = json.loads((config / "assets.json").read_text(encoding="utf-8"))
    if not settings.get("url") or not re.fullmatch(r"[a-f0-9]{64}", settings.get("sha256", "")):
        raise ValueError("Resources are missing. Extract ALGENT-resources.zip into resources/, or set the publisher's HTTPS URL and SHA256 in config/assets.json. See docs/GitHub_배포.md.")
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".install.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise ValueError("Another resource installation is running (.install.lock).") from exc
    os.close(descriptor)
    try:
        with tempfile.TemporaryDirectory(prefix=".install-", dir=root) as directory:
            stage = Path(directory)
            archive = stage / "resources.zip"
            print("설치 자료 압축 파일을 내려받고 있습니다.", flush=True)
            download_archive(settings["url"], archive)
            if sha256(archive) != settings["sha256"]:
                raise ValueError("Resource archive SHA256 mismatch; nothing installed.")
            unpacked = stage / "unpacked"
            unpacked.mkdir()
            extract_verified(archive, unpacked, config)
            for entry in load_manifest(config)["files"]:
                relative = safe_relative(entry["path"])
                target = root / relative
                # Existing symlink directories must never redirect installation.
                if not target.resolve().is_relative_to(root.resolve()):
                    raise ValueError("Destination escapes resource directory")
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(unpacked / relative, target)
            shutil.copyfile(config / "resources-manifest.json", root / "manifest.json")
    finally:
        lock.unlink(missing_ok=True)
    if verify_resources(root, config):
        raise ValueError("Resource verification failed after installation")
    print("설치 자료를 저장하고 검증했습니다.", flush=True)


def ollama_json(route: str, *, payload: dict | None = None, timeout: float = 10) -> dict:
    base = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
    request = urllib.request.Request(base + route, data=json.dumps(payload).encode() if payload is not None else None,
                                     headers={"Content-Type": "application/json"} if payload is not None else {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def model_errors(config: Path = CONFIG) -> list[str]:
    expected = json.loads((config / "models.json").read_text(encoding="utf-8"))["models"]
    current = {item["name"]: item.get("digest", "") for item in ollama_json("/api/tags").get("models", [])}
    return [f"{m['name']}: missing or digest differs" for m in expected if current.get(m["name"]) != m["digest"]]


def wait_for_ollama(attempts: int = 90, delay: float = 2) -> dict:
    """Return Ollama's model list once it answers (about 3 minutes at most)."""
    for attempt in range(attempts):
        try:
            return ollama_json("/api/tags")
        except (OSError, ValueError):
            if attempt == attempts - 1:
                raise RuntimeError("Ollama did not become ready; inspect Ollama logs.")
            time.sleep(delay)
    raise RuntimeError("Ollama readiness requires at least one attempt.")


MEASUREMENT_UNAVAILABLE = ("[안내] 컨테이너 자원 측정을 완료하지 못했습니다. 측정 실패만으로 실행을 "
                           "중단하지 않고 이어서 자료를 준비하며, 실제 오류는 다음 단계에서 확인합니다.")


def show_container_resources() -> None:
    """Print the app container's memory, CPU and disk. Advisory: never blocks START."""
    try:
        import diagnostics
        diagnostics.print_resources(diagnostics.collect_resources())
    except Exception:  # Any measurement failure must not stop resource preparation.
        print(MEASUREMENT_UNAVAILABLE, flush=True)


def prepare_models(config: Path = CONFIG) -> None:
    tags = wait_for_ollama()
    current = {m["name"]: m.get("digest") for m in tags.get("models", [])}
    expected = json.loads((config / "models.json").read_text(encoding="utf-8"))["models"]
    base = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
    for model in expected:
        if current.get(model["name"]) == model["digest"]:
            print(f"저장된 모델 재사용 · {model['name']} (추가 다운로드 0 B)", flush=True)
            continue
        print(f"모델 다운로드 중 · {model['name']}", flush=True)
        request = urllib.request.Request(base + "/api/pull", data=json.dumps({"name": model["name"], "stream": True}).encode(), headers={"Content-Type": "application/json"})
        last_print = 0.0
        with urllib.request.urlopen(request, timeout=7200) as response:
            for line in response:
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                if time.monotonic() - last_print >= 3 or event.get("status") == "success":
                    total, completed = event.get("total"), event.get("completed", 0)
                    if isinstance(total, int) and total > 0 and isinstance(completed, int):
                        print(f"  현재 레이어 {completed / 2**20:.1f} / {total / 2**20:.1f} MiB ({100 * completed / total:.0f}%)", flush=True)
                    else:
                        print(f"  모델 확인 중 · {event.get('status', '')}", flush=True)
                    last_print = time.monotonic()
    errors = model_errors(config)
    if errors:
        raise ValueError("Model fingerprint mismatch. Publisher must review any upstream model change: " + "; ".join(errors))
    print("언어 모델과 임베딩 모델의 파일 검증을 완료했습니다.", flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare-assets", "prepare-models", "verify-assets", "verify-accelerator"])
    # START measures container resources in the same container as asset
    # preparation, saving one container start per launch.
    parser.add_argument("--measure-resources", action="store_true")
    args = parser.parse_args(argv)
    if args.measure_resources:
        show_container_resources()
    try:
        if args.action == "prepare-assets":
            prepare_assets()
        elif args.action == "prepare-models":
            prepare_models()
        elif args.action == "verify-accelerator":
            from model_loading import GpuUnavailable, verify_gpu
            try:
                processor = verify_gpu()
            except GpuUnavailable as exc:
                print(f"GPU 가속 확인 실패 · {exc}", file=sys.stderr)
                return 42
            print("EXAONE 추론 확인 · " + {"gpu": "GPU", "mixed": "CPU + GPU 혼합"}[processor], flush=True)
        else:
            errors = verify_resources()
            if errors:
                raise ValueError("; ".join(errors[:10]))
            print("All resource hashes match.")
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
