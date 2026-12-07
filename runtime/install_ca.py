"""Validate and stage additional public CAs; the caller updates the OS trust store."""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


OWNER = "algae-agent-install-ca"
MARKER = ".algae-ca-managed.json"
MAX_CERT_BYTES = 1024 * 1024
PEM = re.compile(
    rb"\s*-----BEGIN CERTIFICATE-----\s+([A-Za-z0-9+/=\r\n\t ]+)"
    rb"\s*-----END CERTIFICATE-----\s*"
)


def openssl(arguments: list[str], data: bytes) -> bytes:
    try:
        result = subprocess.run(["openssl", *arguments], input=data, capture_output=True,
                                check=False, timeout=15)
    except FileNotFoundError as exc:
        raise ValueError("OpenSSL is required; install the ca-certificates/openssl packages first.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("OpenSSL certificate validation timed out.") from exc
    if result.returncode:
        raise ValueError("OpenSSL rejected the certificate.")
    return result.stdout


def normalize_ca(data: bytes) -> tuple[str, bytes]:
    """Accept exactly one public certificate whose Basic Constraints permit CA use."""
    if len(data) > MAX_CERT_BYTES:
        raise ValueError("CA certificate exceeds the 1 MiB limit.")
    if b"PRIVATE KEY" in data.upper():
        raise ValueError("Private keys must never be included in a CA certificate file.")
    match = PEM.fullmatch(data)
    if match is None:
        raise ValueError("Expected exactly one PEM CERTIFICATE block with no other content.")
    try:
        decoded = base64.b64decode(re.sub(rb"\s", b"", match.group(1)), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid PEM certificate encoding.") from exc
    der = openssl(["x509", "-inform", "PEM", "-outform", "DER"], data)
    if decoded != der:
        raise ValueError("Certificate contains extra or noncanonical DER data.")
    constraints = openssl(["x509", "-inform", "DER", "-noout", "-ext", "basicConstraints"], der)
    if re.search(rb"\bCA:TRUE\b", constraints) is None:
        raise ValueError("Certificate must declare Basic Constraints CA:TRUE.")
    normalized = openssl(["x509", "-inform", "DER", "-outform", "PEM"], der)
    return hashlib.sha256(der).hexdigest(), normalized


def reject_symlink_path(path: Path) -> None:
    absolute = path.absolute()
    for part in (absolute, *absolute.parents):
        if part.is_symlink():
            raise ValueError(f"Symlink paths are not allowed: {part}")


def collect_certificates(source: Path) -> dict[str, bytes]:
    reject_symlink_path(source)
    if not source.is_dir():
        raise ValueError(f"CA source must be a directory: {source}")
    certificates: dict[str, bytes] = {}

    def unreadable(error: OSError) -> None:
        raise error

    for folder, directories, filenames in os.walk(source, followlinks=False, onerror=unreadable):
        base = Path(folder)
        for name in directories + filenames:
            if (base / name).is_symlink():
                raise ValueError(f"Symlinks are not allowed in the CA source: {(base / name).relative_to(source)}")
        for name in sorted(filenames):
            path = base / name
            if path.suffix.lower() != ".crt":
                continue  # Includes host-ca-bundle.pem, manifest.json and placeholders.
            relative = path.relative_to(source)
            if len(relative.parts) != 2 or relative.parts[0] not in {"generated", "custom"}:
                raise ValueError("CA .crt files must be directly inside generated/ or custom/: " + str(relative))
            if not path.is_file():
                raise ValueError(f"CA input is not a regular file: {path.relative_to(source)}")
            if path.stat().st_size > MAX_CERT_BYTES:
                raise ValueError(f"CA certificate is too large: {path.relative_to(source)}")
            try:
                fingerprint, normalized = normalize_ca(path.read_bytes())
            except ValueError as exc:
                raise ValueError(f"Invalid CA file {path.relative_to(source)}: {exc}") from exc
            certificates[fingerprint] = normalized
    return dict(sorted(certificates.items()))


def check_owned_destination(destination: Path) -> None:
    """Refresh only an empty folder or a folder previously owned by this installer."""
    reject_symlink_path(destination)
    if not destination.exists():
        return
    if not destination.is_dir():
        raise ValueError("CA destination must be a directory.")
    children = list(destination.iterdir())
    if not children:
        return
    for child in children:
        if child.is_symlink() or not child.is_file():
            raise ValueError("CA destination contains unsafe entries; no files were changed.")
    try:
        manifest = json.loads((destination / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("CA destination is not an installer-owned directory; no files were changed.") from exc
    if not isinstance(manifest, dict):
        raise ValueError("CA destination ownership manifest must be an object.")
    names = manifest.get("files", [])
    if (manifest.get("managed_by") != OWNER or manifest.get("schema_version") != 1
            or not isinstance(names, list) or not all(isinstance(n, str) and re.fullmatch(r"[a-f0-9]{64}\.crt", n) for n in names)
            or len(names) != len(set(names)) or {p.name for p in children} != set(names) | {MARKER}):
        raise ValueError("CA destination ownership manifest does not match its contents.")


def install_certificates(source: Path, destination: Path) -> list[str]:
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("CA source and destination must be separate directory trees.")
    if destination == destination.parent:
        raise ValueError("A filesystem root cannot be used as the CA destination.")
    certificates = collect_certificates(source)  # Validate everything before any output changes.
    check_owned_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".algae-ca-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "ready"
        backup = Path(temporary) / "previous"
        stage.mkdir()
        stage.chmod(0o755)
        for fingerprint, normalized in certificates.items():
            path = stage / (fingerprint + ".crt")
            path.write_bytes(normalized)
            path.chmod(0o644)
        (stage / MARKER).write_text(json.dumps({"schema_version": 1, "managed_by": OWNER,
                                               "files": [h + ".crt" for h in certificates]},
                                              sort_keys=True, indent=2) + "\n", encoding="utf-8")
        try:
            if destination.exists():
                os.replace(destination, backup)
            os.replace(stage, destination)
        except BaseException:
            if backup.exists() and not destination.exists():
                os.replace(backup, destination)
            raise
    return list(certificates)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("/opt/algae-ca"))
    parser.add_argument("--destination", type=Path,
                        default=Path("/usr/local/share/ca-certificates/algae-agent"))
    args = parser.parse_args()
    try:
        fingerprints = install_certificates(args.source, args.destination)
    except (OSError, ValueError) as exc:
        print(f"CA installation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Staged {len(fingerprints)} verified public CA certificate(s). OS trust update is the caller's next step.")
    for fingerprint in fingerprints:
        print(f"CA SHA256: {fingerprint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
