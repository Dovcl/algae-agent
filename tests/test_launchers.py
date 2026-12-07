"""Exercise launcher control flow without installing Docker or starting containers.

The fake commands log their arguments as NUL-separated records, preserving spaces
and non-ASCII paths. These tests use only Python's standard library and Bash.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")

FAKE_DOCKER = r'''#!/usr/bin/env bash
printf '%s\0' "${APP_PORT-}" "$@" '__END__' >> "$TEST_DOCKER_LOG"
for argument in "$@"; do
  if [ "$argument" = build ]; then
    printf 'Simulated build stdout\n'
    printf 'Simulated build progress on stderr\n' >&2
    if [ -n "${TEST_BUILD_WARNING:-}" ]; then printf '%s\n' "$TEST_BUILD_WARNING" >&2; fi
  fi
  if [ -n "${TEST_FAIL_ON:-}" ] && [ "$argument" = "$TEST_FAIL_ON" ]; then
    printf 'ERROR: Simulated Docker failure: %s\n' "$argument" >&2
    if [ -n "${TEST_ERROR_TEXT:-}" ]; then printf '%s\n' "$TEST_ERROR_TEXT" >&2; fi
    exit 43
  fi
done
case " $* " in
  *' ps -q app '*) printf '%064d\n' 1 ;;
  *' ps -q ollama '*) printf '%064d\n' 2 ;;
  *'/opt/deploy/idle.py instance '*|*'/opt/deploy/idle.py activate '*) printf '%032d\n' 3 ;;
  *' context show '*) printf 'default\n' ;;
esac
exit 0
'''

FAKE_CURL = r'''#!/usr/bin/env bash
printf '%s\0' "$@" '__END__' >> "$TEST_CURL_LOG"
if [ "${TEST_NOT_READY:-0}" = 1 ]; then exit 22; fi
printf '{"ready":true}\n'
'''


@unittest.skipUnless(BASH, "Bash is required for shell launcher integration tests")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="algae launcher test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "한글 deployment"
        (self.root / "scripts").mkdir(parents=True)
        self.bin = self.root / "fakebin"
        self.bin.mkdir()
        for filename in ("start.sh", "stop.sh", "scripts/launch.sh", "scripts/lifecycle.sh"):
            shutil.copyfile(SOURCE / filename, self.root / filename)
        (self.root / "scripts/idle-watch.sh").write_text(
            '#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "$TEST_IDLE_LOG"\nprintf "ready\\n" > "$6"\n', encoding="utf-8")
        (self.root / "scripts/requirements.sh").write_text(
            'requirements_intro() { printf "REQUIREMENTS INTRO\\n"; printf "intro\\n" >> "$TEST_REQUIREMENTS_LOG"; }\n'
            'requirements_docker() { printf "docker\\n" >> "$TEST_REQUIREMENTS_LOG"; }\n'
            'requirements_failure() { printf "failure|%s|%s\\n" "$1" "$2" >> "$TEST_REQUIREMENTS_LOG"; }\n', encoding="utf-8")
        (self.root / ".env.example").write_text(
            "ACCELERATOR=cpu\nAPP_PORT=18321\nSTARTUP_TIMEOUT=1\n", encoding="utf-8"
        )
        for filename in ("compose.yaml", "compose.gpu.yaml"):
            (self.root / filename).write_text("services: {}\n", encoding="utf-8")
        for name, text in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
            path = self.bin / name
            path.write_text(text, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        self.docker_log = self.root / "docker.log"
        self.curl_log = self.root / "curl.log"
        self.idle_log = self.root / "idle.log"
        self.requirements_log = self.root / "requirements.log"
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "TEST_DOCKER_LOG": self.docker_log.as_posix(),
            "TEST_CURL_LOG": self.curl_log.as_posix(),
            "TEST_IDLE_LOG": self.idle_log.as_posix(),
            "TEST_REQUIREMENTS_LOG": self.requirements_log.as_posix(),
            "ALGAE_NO_BROWSER": "1",
            # The deployment file must win over an unrelated inherited variable.
            "APP_PORT": "9999",
            "TEST_FAIL_ON": "",
            "TEST_NOT_READY": "0",
        }

    @staticmethod
    def records(path: Path) -> list[list[str]]:
        if not path.exists():
            return []
        records = []
        record = []
        for token in path.read_bytes().decode("utf-8").split("\0"):
            if token == "__END__":
                records.append(record)
                record = []
            else:
                record.append(token)
        return records

    def launch(self, action="start", **environment):
        self.docker_log.write_bytes(b"")
        self.curl_log.write_bytes(b"")
        result = subprocess.run(
            [BASH, (self.root / "start.sh").as_posix(), action],
            env={**self.env, **environment},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        return result, self.records(self.docker_log)

    def commands(self, records):
        """Remove the Compose prefix and return operation/argument lists."""
        commands = []
        for record in records:
            args = record[1:]  # first logged field is APP_PORT
            if not args or args[0] != "compose" or "-f" not in args:
                continue
            last_file = max(i for i, value in enumerate(args) if value == "-f")
            commands.append(args[last_file + 2 :])
        return commands

    def test_first_start_checks_assets_and_models_before_serving(self):
        result, records = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.commands(records),
            [
                ["config", "--quiet"],
                ["--progress", "plain", "build", "app"],
                ["run", "--rm", "--no-deps", "app", "python", "/opt/deploy/bootstrap.py", "prepare-assets", "--measure-resources"],
                ["up", "-d", "ollama"],
                ["run", "--rm", "--no-deps", "app", "python", "/opt/deploy/bootstrap.py", "prepare-models"],
                ["up", "-d", "app"],
                ["ps", "-q", "app"],
                ["ps", "-q", "app"],
                ["ps", "-q", "ollama"],
            ],
        )
        self.assertTrue(all(record[0] == "18321" for record in records))
        self.assertIn("http://127.0.0.1:18321/api/deployment/ready", self.records(self.curl_log)[0])
        self.assertIn("30 idle minutes", result.stdout)
        self.assertTrue(self.idle_log.exists())
        self.assertTrue(any("activate" in record for record in records))
        self.assertEqual(self.requirements_log.read_text().splitlines(), ["intro", "docker"])
        self.assertLess(result.stdout.index("REQUIREMENTS INTRO"), result.stdout.index("Simulated build stdout"))
        self.assertEqual(
            (self.root / ".env").read_bytes(),
            (self.root / ".env.example").read_bytes(),
        )

    def test_restart_preserves_config_and_nvidia_choice(self):
        config = b"ACCELERATOR=nvidia\r\nAPP_PORT='18322' # local port\r\nSTARTUP_TIMEOUT=1\r\n"
        (self.root / ".env").write_bytes(config)
        # Force the non-macOS branch so this test also runs on macOS without
        # making an unsupported claim about macOS NVIDIA support.
        uname = self.bin / "uname"
        uname.write_text("#!/usr/bin/env bash\nprintf 'Linux\\n'\n", encoding="utf-8")
        uname.chmod(0o755)
        for _ in range(2):
            result, records = self.launch()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.root / ".env").read_bytes(), config)
            self.assertTrue(all(record[0] == "18322" for record in records))
            compose = [record for record in records if "--project-directory" in record]
            self.assertTrue(compose)
            self.assertTrue(all((self.root / "compose.gpu.yaml").as_posix() in record for record in compose))

    def test_stop_preserves_volumes_and_does_not_build(self):
        result, records = self.launch("stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.commands(records), [["config", "--quiet"], ["down"]])
        self.assertFalse(self.records(self.curl_log))
        self.assertFalse(self.requirements_log.exists())

    def test_zero_disables_watchdog_but_rearms_app_for_manual_use(self):
        (self.root / ".env").write_text("IDLE_SHUTDOWN_MINUTES=0\n", encoding="utf-8")
        result, records = self.launch(IDLE_SHUTDOWN_MINUTES="999")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.idle_log.exists())
        self.assertTrue(any("activate" in record for record in records))
        self.assertIn("disabled", result.stdout)

    def test_invalid_idle_setting_fails_before_docker(self):
        for value in ("-1", "10081", "1.5", "$(exit 0)", "", "1000000"):
            with self.subTest(value=value):
                (self.root / ".env").write_text(f"IDLE_SHUTDOWN_MINUTES={value}\n", encoding="utf-8")
                result, records = self.launch()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(records)

    def test_activation_failure_is_not_reported_as_ready(self):
        result, records = self.launch(TEST_FAIL_ON="activate")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.idle_log.exists())
        self.assertNotIn("Ready:", result.stdout)

    def test_failures_abort_before_later_steps(self):
        for failing_step in ("build", "prepare-assets", "prepare-models"):
            with self.subTest(failing_step=failing_step):
                result, records = self.launch(TEST_FAIL_ON=failing_step)
                self.assertEqual(result.returncode, 43)
                self.assertNotIn(["up", "-d", "app"], self.commands(records))
                self.assertFalse(self.records(self.curl_log))

    def test_config_failure_stops_before_build(self):
        result, records = self.launch(TEST_FAIL_ON="config")
        self.assertEqual(result.returncode, 43)
        self.assertEqual(self.commands(records), [["config", "--quiet"]])

    def test_failed_build_logs_both_streams_and_preserves_native_exit(self):
        result, records = self.launch(TEST_FAIL_ON="build")
        self.assertEqual(result.returncode, 43)
        logs = list((self.root / ".runtime").glob("build-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertRegex(logs[0].name, r"^build-\d{8}-\d{6}\.log$")
        text = logs[0].read_text(encoding="utf-8")
        self.assertIn("Simulated build stdout", text)
        self.assertIn("Simulated build progress on stderr", text)
        self.assertIn("ERROR: Simulated Docker failure: build", text)
        self.assertIn(str(logs[0]), result.stderr)
        self.assertFalse(any("prepare-assets" in record for record in records))
        self.assertIn("failure|43|build", self.requirements_log.read_text())
        starts = [p for p in (self.root / ".runtime").glob("start-*.log") if not p.name.endswith('-command.log')]
        self.assertEqual(len(starts), 1)
        self.assertIn("ERROR: Simulated Docker failure: build", starts[0].read_text())

    def test_real_failure_helper_sees_nonbuild_gpu_and_disk_error_without_container(self):
        shutil.copyfile(SOURCE / 'scripts/requirements.sh', self.root / 'scripts/requirements.sh')
        for phase, text, kind in (
            ('up', 'could not select device driver "nvidia" with capabilities: [[gpu]] PRIVATE-SENTINEL', 'gpu_missing'),
            ('prepare-assets', 'No space left on device PRIVATE-SENTINEL', 'disk'),
        ):
            with self.subTest(phase=phase):
                result, _ = self.launch(TEST_FAIL_ON=phase, TEST_ERROR_TEXT=text)
                self.assertEqual(result.returncode, 43, result.stdout + result.stderr)
                reports = list((self.root / '.runtime').glob('requirements-report-*.txt'))
                report = max(reports, key=lambda p: p.stat().st_mtime_ns).read_text()
                self.assertIn('kind=' + kind, report)
                self.assertNotIn('PRIVATE-SENTINEL', report)
                self.assertIn('[시작 실패 안내]', result.stdout)

    def test_old_recovered_build_warning_does_not_explain_later_timeout(self):
        shutil.copyfile(SOURCE / 'scripts/requirements.sh', self.root / 'scripts/requirements.sh')
        result, _ = self.launch(TEST_BUILD_WARNING='CERTIFICATE_VERIFY_FAILED temporary retry then recovered', TEST_NOT_READY='1')
        self.assertNotEqual(result.returncode, 0)
        report = next((self.root / '.runtime').glob('requirements-report-*.txt')).read_text()
        self.assertIn('kind=unknown', report)
        self.assertNotIn('kind=tls', report)

    def test_repeated_builds_keep_previous_logs(self):
        for _ in range(2):
            result, _records = self.launch(TEST_FAIL_ON="build")
            self.assertEqual(result.returncode, 43)
        logs = list((self.root / ".runtime").glob("build-*.log"))
        self.assertEqual(len(logs), 2)
        for log in logs:
            self.assertIn("ERROR: Simulated Docker failure: build", log.read_text(encoding="utf-8"))

    def test_invalid_or_executable_config_is_rejected_without_execution(self):
        marker = self.root / "injected"
        for port in (f"$(touch '{marker.as_posix()}')", "65536", "-1", "", "12345678901234567890"):
            with self.subTest(port=port):
                (self.root / ".env").write_text(f"ACCELERATOR=cpu\nAPP_PORT={port}\n", encoding="utf-8")
                result, records = self.launch()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(records)
                self.assertFalse(marker.exists())

    def test_readiness_failure_is_failure_and_prints_diagnostics(self):
        result, records = self.launch(TEST_NOT_READY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("readiness timed out", result.stderr)
        self.assertEqual(self.commands(records)[-2], ["ps"])
        logs = self.commands(records)[-1]
        self.assertEqual(logs[:2], ["logs", "--since"])
        self.assertEqual(logs[3:], ["--tail", "60", "app", "ollama"])
        self.assertIn("failure|1|ready", self.requirements_log.read_text())
        self.assertNotIn("Ready:", result.stdout)

    def test_status_returns_failure_for_unready_app(self):
        result, records = self.launch("status", TEST_NOT_READY="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.commands(records), [["config", "--quiet"], ["ps", "--all"]])

    def test_invalid_action_does_not_touch_docker_or_config(self):
        result, records = self.launch("invalid")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(records)
        self.assertFalse((self.root / ".env").exists())


if __name__ == "__main__":
    unittest.main()
