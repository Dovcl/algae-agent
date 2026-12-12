"""Release archives must exclude private files and keep executable launchers."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("package_release", ROOT / "scripts/package_release.py")
package = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package)


class PackagingTests(unittest.TestCase):
    def test_portable_only_accepts_the_reviewed_cpu_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dist").mkdir()
            (root / "config").mkdir()
            archive = root / "dist" / package.CPU_ARCHIVE
            archive.write_bytes(b"example cpu image")
            (root / "config/cpu-image.sha256").write_text(f"{package.sha256(archive)}  {archive.name}\n")
            self.assertEqual(package.verified_cpu_archive(root), archive)
            archive.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "differs"):
                package.verified_cpu_archive(root)

    def test_allowlist_excludes_env_resources_and_unlisted_vendor_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in package.ROOT_FILES:
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("example", encoding="utf-8")
            (root / "SOURCE_MANIFEST.json").write_text(json.dumps({"files": []}), encoding="utf-8")
            for name in (".env", "resources/private.csv", ".git/config", "dist/old.zip", "vendor/local-secret.txt",
                         "certificates/generated/root.crt", "certificates/generated/host-ca-bundle.pem",
                         "certificates/generated/manifest.json", "certificates/custom/company.crt"):
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("PRIVATE-SENTINEL", encoding="utf-8")
            result = package.source_files(root)
            self.assertTrue(result)
            self.assertEqual([p.relative_to(root).as_posix() for p in result if "certificates" in p.parts],
                             ["certificates/.gitkeep"])
            self.assertFalse(any(b"PRIVATE-SENTINEL" in path.read_bytes() for path in result))

    def test_changed_snapshot_stops_release_before_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "vendor").mkdir()
            (root / "vendor/code.py").write_text("unexpected modification", encoding="utf-8")
            (root / "SOURCE_MANIFEST.json").write_text(json.dumps({"files": [
                {"destination": "vendor/code.py", "deployed_sha256": "0" * 64}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Snapshot changed"):
                package.source_files(root)

    def test_zip_keeps_posix_launch_permission_and_matches_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "start.sh"
            script.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
            target = root / "release.zip"
            package.write_zip(target, [(script, "ALGENT/start.sh")])
            first_digest = package.sha256(target)
            package.write_zip(target, [(script, "ALGENT/start.sh")])
            self.assertEqual(first_digest, package.sha256(target))
            self.assertEqual(target.with_suffix(".zip.sha256").read_text().split()[0], first_digest)
            with zipfile.ZipFile(target) as archive:
                self.assertEqual((archive.getinfo("ALGENT/start.sh").external_attr >> 16) & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
