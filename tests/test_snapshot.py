"""Check version-controlled snapshot integrity, with optional local resource checks."""
import ast
import hashlib
import json
from pathlib import Path, PurePosixPath
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads((ROOT / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
        cls.resources = json.loads((ROOT / "config/resources-manifest.json").read_text(encoding="utf-8"))

    def test_all_vendored_sources_match_reviewed_hashes(self):
        seen = set()
        for entry in self.snapshot["files"]:
            name = entry["destination"]
            self.assertNotIn(name, seen)
            seen.add(name)
            if not name.startswith("vendor/"):
                continue
            path = ROOT / name
            with self.subTest(path=name):
                self.assertTrue(path.is_file())
                self.assertFalse(path.is_symlink())
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), entry["deployed_sha256"])
                self.assertEqual(path.stat().st_size, entry["size"])

    def test_committed_resource_manifest_matches_source_manifest(self):
        data = (ROOT / "config/resources-manifest.json").read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), self.snapshot["resources_manifest_sha256"])

    def test_snapshot_has_no_private_or_machine_specific_file_paths(self):
        for entry in self.snapshot["files"]:
            for field in ("source_path", "destination"):
                with self.subTest(path=entry[field]):
                    path = PurePosixPath(entry[field])
                    self.assertFalse(path.is_absolute())
                    self.assertNotIn("..", path.parts)
                    self.assertNotIn(".env", path.parts)
                    self.assertNotIn(".git", path.parts)
                    self.assertNotIn(".venv", path.parts)
                    self.assertNotIn("node_modules", path.parts)
                    self.assertNotIn("logs", path.parts)
                    self.assertNotIn("__pycache__", path.parts)
                    self.assertNotIn(path.suffix.lower(), {".pem", ".key", ".p12", ".pfx"})

    def test_runtime_python_sources_parse_without_generating_bytecode(self):
        paths = list((ROOT / "runtime").glob("*.py")) + list((ROOT / "scripts").glob("*.py"))
        paths += [ROOT / e["destination"] for e in self.snapshot["files"]
                  if e["destination"].startswith("vendor/") and e["destination"].endswith(".py")]
        for path in paths:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def test_local_resources_match_if_present(self):
        entries = self.resources["files"]
        if not any((ROOT / "resources" / e["path"]).is_file() for e in entries):
            self.skipTest("Source-only checkout: runtime resource payload is intentionally absent.")
        for entry in entries:
            path = ROOT / "resources" / entry["path"]
            with self.subTest(path=entry["path"]):
                self.assertTrue(path.is_file(), "Partial resource payload; restore all release assets.")
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), entry["sha256"])
                self.assertEqual(path.stat().st_size, entry["size"])
        self.assertEqual(self.resources["total_bytes"], sum(e["size"] for e in entries))


if __name__ == "__main__":
    unittest.main()
