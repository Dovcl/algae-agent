"""The full agent check is reused only while every input it depends on is unchanged."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class AgentValidationReuseTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "runtime"))
        self.addCleanup(lambda: sys.path.remove(str(ROOT / "runtime")))
        import serve
        self.serve = serve
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        self.config = base / "config"
        self.config.mkdir()
        (self.config / "resources-manifest.json").write_text('{"files": ["v1"]}', encoding="utf-8")
        self.model = base / "agent/MODEL_C4_V4"
        (self.model / "specs").mkdir(parents=True)
        (self.model / "forecast_service.py").write_text("VERSION = 1\n", encoding="utf-8")
        (self.model / "specs/registry.json").write_text("{}", encoding="utf-8")
        (self.model / "__pycache__").mkdir()
        self.venv = base / "agent-venv"
        self.packages = self.venv / "lib/python3.12/site-packages"
        (self.packages / "torch-2.5.1+cpu.dist-info").mkdir(parents=True)
        (self.venv / "pyvenv.cfg").write_text("version = 3.12.16\n", encoding="utf-8")
        self.logs = base / "logs"
        environment = patch.dict(os.environ, {
            "C4_MODEL_DIR": str(self.model), "C4_PYTHON": str(self.venv / "bin/python"), "AGENT_LOG_DIR": str(self.logs)})
        environment.start()
        self.addCleanup(environment.stop)
        configuration = patch.object(serve, "CONFIG", self.config)
        configuration.start()
        self.addCleanup(configuration.stop)

    def validate(self, side_effect=None):
        with patch.object(self.serve.subprocess, "run", side_effect=side_effect) as run, patch("sys.stdout"):
            result = self.serve.validate_agent_once()
        return result, run

    def test_first_start_runs_the_full_check_with_the_agent_python(self):
        result, run = self.validate()
        self.assertEqual(result, "validated")
        run.assert_called_once_with([str(self.venv / "bin/python"), str(ROOT / "runtime/validate_agent.py")],
                                    check=True, timeout=180)
        record = json.loads((self.logs / self.serve.VALIDATION_RECORD).read_text(encoding="utf-8"))
        self.assertEqual(record["key"], self.serve.agent_validation_key())

    def test_unchanged_inputs_reuse_the_passed_check(self):
        self.validate()
        result, run = self.validate()
        self.assertEqual(result, "reused")
        run.assert_not_called()

    def test_each_input_change_runs_the_check_again(self):
        changes = {
            "resource manifest": lambda: (self.config / "resources-manifest.json").write_text('{"files": ["v2"]}'),
            "agent code": lambda: (self.model / "forecast_service.py").write_text("VERSION = 2\n"),
            "new agent file": lambda: (self.model / "specs/extra.json").write_text("{}"),
            "package version": lambda: (self.packages / "torch-2.5.1+cpu.dist-info").rename(self.packages / "torch-2.6.0+cpu.dist-info"),
            "python": lambda: (self.venv / "pyvenv.cfg").write_text("version = 3.12.17\n"),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.validate()
                change()
                result, run = self.validate()
                self.assertEqual(result, "validated")
                run.assert_called_once()

    def test_bytecode_caches_do_not_force_a_check(self):
        self.validate()
        (self.model / "__pycache__/forecast_service.cpython-312.pyc").write_bytes(b"cache")
        self.assertEqual(self.validate()[0], "reused")

    def test_failed_check_records_nothing_and_runs_again(self):
        failure = subprocess.CalledProcessError(1, "validate_agent.py")
        with self.assertRaises(subprocess.CalledProcessError):
            self.validate(side_effect=failure)
        self.assertFalse((self.logs / self.serve.VALIDATION_RECORD).exists())
        self.assertEqual(self.validate()[0], "validated")

    def test_damaged_record_runs_the_check_again(self):
        self.logs.mkdir()
        for content in ("not json", "[]", '{"key": "0"}'):
            with self.subTest(content=content):
                (self.logs / self.serve.VALIDATION_RECORD).write_text(content, encoding="utf-8")
                self.assertEqual(self.validate()[0], "validated")

    def test_unwritable_record_does_not_block_startup(self):
        self.logs.write_text("a file where the log directory should be", encoding="utf-8")
        result, run = self.validate()
        self.assertEqual(result, "validated")
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
