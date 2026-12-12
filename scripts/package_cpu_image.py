#!/usr/bin/env python3
"""Package verified Ollama 0.40.7 linux/amd64 CPU binaries for offline docker load.

Publisher tool: Python 3.10+, zstd, internet. Never uses a host Docker daemon.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "algent/ollama-cpu:0.40.7-amd64"
ARCHIVE = "ALGENT-ollama-cpu-linux-amd64.tar.gz"
BASE = "https://registry-1.docker.io/v2/ollama/ollama/"
MANIFEST = "8babfca46f115f01978ebe6a954f300e999d9f80d62b0560590d33cfbb422358"
RELEASE_SHA = "7f082e625b4c334df84ed1558fe282d6d8091fe3545790aef30b3a9c50d44d41"
LICENSE_SHA = "5934ed2ce0d15154bcdb9c85203210abac0da4314af34081e36df4599f90b226"
UPSTREAM_COMMIT = "2cd63f7a15039ccd790e97b31edc091fa1707c56"


def digest(path):
    check = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            check.update(block)
    return check.hexdigest()


def download(url, path, expected, headers=None):
    if not path.is_file() or digest(path) != expected:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=90) as response:
            with path.open("wb") as dest:
                shutil.copyfileobj(response, dest, length=1024 * 1024)
        if digest(path) != expected:
            raise ValueError(f"공식 SHA-256 불일치: {path.name}")
    return path


def file_member(tar, name, path):
    member = tarfile.TarInfo(name)
    member.size = path.stat().st_size
    member.mode = 0o644
    with path.open("rb") as stream:
        tar.addfile(member, stream)


def make_cpu_layer(target, release, license_path):
    required = {"GO_LICENSE", "LLAMA_CPP_LICENSE", "llama-server", "libggml-cpu-x64.so"}
    with tarfile.open(target, "w", format=tarfile.GNU_FORMAT) as result, \
            subprocess.Popen(["zstd", "-dc", str(release)], stdout=subprocess.PIPE) as decompressor:
        with tarfile.open(fileobj=decompressor.stdout, mode="r|") as source:
            for member in source:
                path = PurePosixPath(member.name)
                if path.parent != PurePosixPath("lib/ollama") or member.isdir():
                    continue  # CUDA and Vulkan live in separate subdirectories.
                if not (member.isfile() or member.issym()) or (member.issym() and "/" in member.linkname):
                    raise ValueError(f"Unexpected upstream CPU file: {member.name}")
                member.name = "usr/" + str(path)
                member.uid = member.gid = member.mtime = 0
                member.uname = member.gname = ""
                stream = source.extractfile(member) if member.isfile() else None
                result.addfile(member, stream)
                required.discard(path.name)
        # tarfile's streaming reader may stop at the first end-of-archive record.
        while decompressor.stdout.read(1024 * 1024):
            pass
        if decompressor.wait() or required:
            raise ValueError(f"Incomplete official CPU runtime: {required}")
        file_member(result, "usr/share/doc/ollama/LICENSE", license_path)


def package(cache, out, work):
    with urllib.request.urlopen("https://auth.docker.io/token?service=registry.docker.io&scope=repository:ollama/ollama:pull", timeout=30) as r:
        token = json.load(r)["token"]
    auth = {"Authorization": "Bearer " + token, "Accept": "application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json"}
    manifest = json.loads(download(BASE + "manifests/sha256:" + MANIFEST, cache / "manifest.json", MANIFEST, auth).read_bytes())
    config_sha = manifest["config"]["digest"].removeprefix("sha256:")
    original = json.loads(download(BASE + "blobs/sha256:" + config_sha, cache / "original.json", config_sha, auth).read_bytes())
    # This immutable manifest has three independently verified OS, system
    # package and Ollama executable layers, followed by the GPU library layer.
    if original["architecture"] != "amd64" or len(manifest["layers"]) != 4:
        raise ValueError("Unexpected platform or layer layout")
    layers, diff_ids = [], []
    for descriptor, diff_id in zip(manifest["layers"][:3], original["rootfs"]["diff_ids"]):
        sha = descriptor["digest"].removeprefix("sha256:")
        blob = download(BASE + "blobs/sha256:" + sha, cache / sha, sha, auth)
        layer = work / (sha + ".tar")
        with gzip.open(blob, "rb") as source, layer.open("wb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)
        if "sha256:" + digest(layer) != diff_id:
            raise ValueError("Upstream uncompressed layer checksum mismatch")
        layers.append(layer)
        diff_ids.append(diff_id)
    release = download("https://github.com/ollama/ollama/releases/download/v0.40.7/ollama-linux-amd64.tar.zst",
                       cache / "ollama-linux-amd64.tar.zst", RELEASE_SHA)
    license_path = download(f"https://raw.githubusercontent.com/ollama/ollama/{UPSTREAM_COMMIT}/LICENSE",
                            cache / "LICENSE", LICENSE_SHA)
    layer = work / "cpu.tar"
    make_cpu_layer(layer, release, license_path)
    layers.append(layer)
    diff_ids.append("sha256:" + digest(layer))
    config = {"architecture": "amd64", "os": "linux", "rootfs": {"type": "layers", "diff_ids": diff_ids},
              "history": [{"created_by": name} for name in ("Ubuntu", "System packages", "Ollama", "CPU runners")],
              "config": {"Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "OLLAMA_HOST=0.0.0.0:11434"],
                         "Entrypoint": ["/usr/bin/ollama"], "Cmd": ["serve"], "ExposedPorts": {"11434/tcp": {}},
                         "Labels": {"org.opencontainers.image.version": "0.40.7", "org.opencontainers.image.revision": UPSTREAM_COMMIT}}}
    config_path = work / "cpu-config.json"
    config_path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
    image_id = digest(config_path)
    names = [diff_id.removeprefix("sha256:") + "/layer.tar" for diff_id in diff_ids]
    manifest_path = work / "save-manifest.json"
    manifest_path.write_text(json.dumps([{"Config": image_id + ".json", "RepoTags": [IMAGE], "Layers": names}]), encoding="utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with temporary.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=6) as compressed, \
                tarfile.open(fileobj=compressed, mode="w|", format=tarfile.GNU_FORMAT) as archive:
            file_member(archive, "manifest.json", manifest_path)
            file_member(archive, image_id + ".json", config_path)
            for name, path in zip(names, layers):
                file_member(archive, name, path)
        temporary.chmod(0o644)
        temporary.replace(out)
    finally:
        temporary.unlink(missing_ok=True)
    archive_sha = digest(out)
    out.with_name(out.name + ".sha256").write_text(f"{archive_sha}  {out.name}\n", encoding="ascii")
    print(f"{out}: {out.stat().st_size:,} bytes\narchive sha256: {archive_sha}\nimage ID: sha256:{image_id}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, help="Reuse hash-checked upstream artifacts in this directory")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / ARCHIVE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="algent-cpu-build-") as directory:
        work = Path(directory)
        cache = args.cache or work / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        package(cache, args.output.resolve(), work)


if __name__ == "__main__":
    main()
