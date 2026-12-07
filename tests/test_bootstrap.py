"""Installer integrity checks; no network, containers, or external model needed."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import warnings
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment_bootstrap", ROOT / "runtime/bootstrap.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.config = self.base / "config"
        self.config.mkdir()
        self.resources = self.base / "resources"
        self.resources.mkdir()
        self.payload = {"DATA/site.csv": b"Date,value\n2023-01-01,42\n", "index/chunks.jsonl": b'{"text":"evidence"}\n'}
        manifest = {"schema_version": 1, "files": [
            {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in self.payload.items()]}
        self.write_json("resources-manifest.json", manifest)
        self.write_json("assets.json", {"url": "", "sha256": ""})

    def write_json(self, filename, value):
        (self.config / filename).write_text(json.dumps(value), encoding="utf-8")

    def archive(self, entries=None, filename="resources.zip"):
        path = self.base / filename
        with zipfile.ZipFile(path, "w") as zipped:
            for name, data in (self.payload.items() if entries is None else entries):
                zipped.writestr(name, data)
        return path

    def put_resources(self):
        for name, data in self.payload.items():
            path = self.resources / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def configure_download(self, archive, digest=None):
        self.write_json("assets.json", {"url": "https://example.invalid/resources.zip",
                                       "sha256": digest or bootstrap.sha256(archive)})

    def test_path_traversal_and_windows_paths_rejected(self):
        for path in ("../escape", "/absolute", "a/../escape", "C:/escape", "a\\escape", "a//b", "./a"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                bootstrap.safe_relative(path)

    def test_archive_traversal_cannot_escape_staging_directory(self):
        path = self.archive([("../outside.txt", b"bad")])
        with self.assertRaises(ValueError):
            bootstrap.extract_verified(path, self.resources, self.config)
        self.assertFalse((self.base / "outside.txt").exists())

    def test_archive_symlink_rejected(self):
        path = self.base / "link.zip"
        info = zipfile.ZipInfo("DATA/site.csv")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(path, "w") as zipped:
            zipped.writestr(info, "../../outside")
        with self.assertRaises(ValueError):
            bootstrap.extract_verified(path, self.resources, self.config)

    def test_duplicate_archive_path_rejected(self):
        name, data = next(iter(self.payload.items()))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            path = self.archive([(name, data), (name, data)])
        with self.assertRaises(ValueError):
            bootstrap.extract_verified(path, self.resources, self.config)

    def test_archive_unlisted_file_rejected(self):
        path = self.archive([*self.payload.items(), ("unexpected.py", b"print('bad')")])
        with self.assertRaises(ValueError):
            bootstrap.extract_verified(path, self.resources, self.config)

    def test_resource_digest_mismatch_rejected_even_when_size_matches(self):
        entries = list(self.payload.items())
        name, data = entries[0]
        entries[0] = (name, b"x" * len(data))
        with self.assertRaisesRegex(ValueError, "validation failed"):
            bootstrap.extract_verified(self.archive(entries), self.resources, self.config)

    def test_missing_member_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            bootstrap.extract_verified(self.archive(list(self.payload.items())[:1]), self.resources, self.config)

    def test_missing_resources_without_url_fails_with_actionable_message(self):
        with self.assertRaisesRegex(ValueError, "Resources are missing"):
            bootstrap.prepare_assets(self.resources, self.config)

    def test_valid_existing_resources_are_not_replaced_or_downloaded(self):
        self.put_resources()
        before = {name: (self.resources / name).stat().st_mtime_ns for name in self.payload}
        with patch.object(bootstrap, "download_archive") as download:
            bootstrap.prepare_assets(self.resources, self.config)
            download.assert_not_called()
        self.assertEqual(before, {name: (self.resources / name).stat().st_mtime_ns for name in self.payload})

    def test_changed_existing_resources_preserved_and_never_downloaded(self):
        self.put_resources()
        path = self.resources / "DATA/site.csv"
        path.write_bytes(b"user-modified data")
        with patch.object(bootstrap, "download_archive") as download:
            with self.assertRaisesRegex(ValueError, "Existing resources changed"):
                bootstrap.prepare_assets(self.resources, self.config)
            download.assert_not_called()
        self.assertEqual(path.read_bytes(), b"user-modified data")

    def test_missing_resource_under_external_parent_symlink_is_not_installed(self):
        outside = self.base / "outside"
        outside.mkdir()
        try:
            (self.resources / "DATA").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory symlinks unavailable: {exc}")
        self.assertIn("unsafe: DATA/site.csv", bootstrap.verify_resources(self.resources, self.config))
        with patch.object(bootstrap, "download_archive") as download:
            with self.assertRaisesRegex(ValueError, "Existing resources changed"):
                bootstrap.prepare_assets(self.resources, self.config)
            download.assert_not_called()
        self.assertEqual(list(outside.iterdir()), [])

    def test_manifested_file_symlink_is_rejected_without_touching_target(self):
        self.put_resources()
        path = self.resources / "DATA/site.csv"
        outside = self.base / "outside.csv"
        outside.write_bytes(self.payload["DATA/site.csv"])
        path.unlink()
        try:
            path.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"File symlinks unavailable: {exc}")
        self.assertIn("unsafe: DATA/site.csv", bootstrap.verify_resources(self.resources, self.config))
        with self.assertRaises(ValueError):
            bootstrap.prepare_assets(self.resources, self.config)
        self.assertEqual(outside.read_bytes(), self.payload["DATA/site.csv"])

    def test_archive_digest_failure_installs_nothing_and_removes_lock(self):
        archive = self.archive()
        self.configure_download(archive, "0" * 64)
        with patch.object(bootstrap, "download_archive", side_effect=lambda url, target: shutil.copyfile(archive, target)):
            with self.assertRaisesRegex(ValueError, "archive SHA256 mismatch"):
                bootstrap.prepare_assets(self.resources, self.config)
        self.assertEqual(list(self.resources.iterdir()), [])

    def test_verified_download_installs_all_resources_and_trusted_manifest(self):
        archive = self.archive([*self.payload.items(), ("manifest.json", b'{"untrusted":true}')])
        self.configure_download(archive)
        with patch.object(bootstrap, "download_archive", side_effect=lambda url, target: shutil.copyfile(archive, target)):
            bootstrap.prepare_assets(self.resources, self.config)
        self.assertEqual(bootstrap.verify_resources(self.resources, self.config), [])
        self.assertEqual((self.resources / "manifest.json").read_bytes(),
                         (self.config / "resources-manifest.json").read_bytes())
        self.assertFalse((self.resources / ".install.lock").exists())

    def test_insecure_download_url_rejected_before_network(self):
        with patch.object(bootstrap.urllib.request, "urlopen") as network:
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                bootstrap.download_archive("http://example.invalid/asset.zip", self.base / "unused.zip")
            network.assert_not_called()

    def test_missing_or_changed_model_digest_reported(self):
        self.write_json("models.json", {"models": [{"name": "model:tag", "digest": "a" * 64}]})
        for models in ([], [{"name": "model:tag", "digest": "b" * 64}]):
            with self.subTest(models=models), patch.object(bootstrap, "ollama_json", return_value={"models": models}):
                self.assertEqual(len(bootstrap.model_errors(self.config)), 1)
        with patch.object(bootstrap, "ollama_json", return_value={"models": [{"name": "model:tag", "digest": "a" * 64}]}):
            self.assertEqual(bootstrap.model_errors(self.config), [])


    def test_wait_for_ollama_retries_until_ready_then_gives_up(self):
        ready = {"models": []}
        with patch.object(bootstrap, "ollama_json", side_effect=[OSError("down"), ValueError("partial"), ready]) as call, \
                patch.object(bootstrap.time, "sleep") as sleep:
            self.assertIs(bootstrap.wait_for_ollama(attempts=5, delay=0.5), ready)
        self.assertEqual(call.call_count, 3)
        self.assertEqual([c.args for c in sleep.call_args_list], [(0.5,), (0.5,)])
        with patch.object(bootstrap, "ollama_json", side_effect=OSError("down")) as call, patch.object(bootstrap.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "Ollama did not become ready"):
                bootstrap.wait_for_ollama(attempts=3, delay=0)
        self.assertEqual(call.call_count, 3)

    def run_main(self, argv, diagnostics, prepare_error=None):
        output = io.StringIO()
        with patch.dict(sys.modules, {"diagnostics": diagnostics}), \
                patch.object(bootstrap, "prepare_assets", side_effect=prepare_error) as prepare, \
                redirect_stdout(output), patch("sys.stderr", io.StringIO()):
            code = bootstrap.main(argv)
        return code, output.getvalue(), prepare

    def test_resource_measurement_shares_the_asset_container(self):
        report = {"memory": "measured"}
        diagnostics = types.SimpleNamespace(collect_resources=Mock(return_value=report), print_resources=Mock())
        code, output, prepare = self.run_main(["prepare-assets", "--measure-resources"], diagnostics)
        self.assertEqual(code, 0)
        diagnostics.print_resources.assert_called_once_with(report)
        prepare.assert_called_once_with()
        self.assertNotIn(bootstrap.MEASUREMENT_UNAVAILABLE, output)

    def test_failed_measurement_warns_and_still_prepares_assets(self):
        diagnostics = types.SimpleNamespace(collect_resources=Mock(side_effect=PermissionError("cgroup")), print_resources=Mock())
        code, output, prepare = self.run_main(["prepare-assets", "--measure-resources"], diagnostics)
        self.assertEqual(code, 0)
        self.assertIn(bootstrap.MEASUREMENT_UNAVAILABLE, output)
        prepare.assert_called_once_with()

    def test_asset_failure_still_fails_after_measurement(self):
        diagnostics = types.SimpleNamespace(collect_resources=Mock(return_value={}), print_resources=Mock())
        code, _, _ = self.run_main(["prepare-assets", "--measure-resources"], diagnostics, ValueError("missing"))
        self.assertEqual(code, 1)

    def test_assets_without_flag_do_not_measure(self):
        diagnostics = types.SimpleNamespace(collect_resources=Mock(), print_resources=Mock())
        code, _, prepare = self.run_main(["prepare-assets"], diagnostics)
        self.assertEqual(code, 0)
        diagnostics.collect_resources.assert_not_called()
        prepare.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
