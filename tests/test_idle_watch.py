"""Run the real host watchdog against deterministic fake Docker containers.

These tests neither contact Docker nor stop any real process/container. The fake
clock is the shell sleep command, so retries complete without 15-second waits.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


SOURCE = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
APP_ID = "a" * 64
OLLAMA_ID = "b" * 64
INSTANCE = "c" * 32

FAKE_DOCKER = r'''
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["TEST_WATCH_ROOT"])
config = json.loads((root / "config.json").read_text())
state_path = root / "state.json"
state = json.loads(state_path.read_text()) if state_path.exists() else {}
args = sys.argv[1:]
with (root / "docker.jsonl").open("a") as log:
    log.write(json.dumps({"args": args, "context": os.environ.get("DOCKER_CONTEXT")}) + "\n")

def finish(code=0):
    state_path.write_text(json.dumps(state))
    raise SystemExit(code)

def next_result(operation, default):
    index = state.get(operation, 0)
    state[operation] = index + 1
    values = config.get(operation, [default])
    return values[min(index, len(values) - 1)]

app, ollama = config["app"], config["ollama"]
if args and args[0] == "inspect":
    container = args[-1]
    if container not in (app, ollama):
        finish(97)
    if container == app:
        state["cycle"] = state.get("cycle", 0) + 1
    cycle = state.get("cycle", 1)
    if cycle > config.get("missing_after_cycle", 100):
        finish(1)
    service = "app" if container == app else "ollama"
    values = {"started": "2026-12-04T00:00:00Z", "running": "true",
              "project": "test-project", "service": service}
    if service == "app" and state.get("app_stopped"):
        values["running"] = "false"
    changes = config.get("snapshots", {}).get(str(cycle), {}).get(service, {})
    values.update(changes)
    print("|".join(values[key] for key in ("started", "running", "project", "service")))
    finish()
if args[:4] == ["exec", app, "python", "/opt/deploy/idle.py"]:
    if args[5:] != ["--instance", config["instance"]]:
        finish(97)
    operation = args[4]
    if operation not in ("probe", "confirm"):
        finish(97)
    finish(next_result(operation, 10))
if args == ["stop", "--time", "30", app, ollama]:
    result = next_result("stop", 0)
    if config.get("partial_stop") and result != 0:
        state["app_stopped"] = True
    finish(result)
finish(97)
'''

FAKE_SLEEP = r'''
import os
from pathlib import Path
import sys
import time
path = Path(os.environ["TEST_WATCH_ROOT"]) / "sleep-count"
count = int(path.read_text()) + 1 if path.exists() else 1
path.write_text(str(count))
if count > 80:
    print("Unexpected endless watchdog retry", file=sys.stderr)
    raise SystemExit(89)
time.sleep(0.01)
'''


@unittest.skipUnless(BASH, "Bash is required for host watchdog integration tests")
class IdleWatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="algae idle watch ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "한글 deployment"
        (self.root / "scripts").mkdir(parents=True)
        self.bin = self.root / "fakebin"
        self.bin.mkdir()
        for name in ("idle-watch.sh", "lifecycle.sh"):
            shutil.copyfile(SOURCE / "scripts" / name, self.root / "scripts" / name)
        for name, source in (("docker", FAKE_DOCKER), ("sleep", FAKE_SLEEP)):
            implementation = self.bin / (name + ".py")
            implementation.write_text(source, encoding="utf-8")
            executable = self.bin / name
            executable.write_text(
                "#!/usr/bin/env bash\nexec " + shlex.quote(sys.executable) + " "
                + shlex.quote(str(implementation)) + ' "$@"\n', encoding="utf-8")
            executable.chmod(0o755)
        self.env = {**os.environ, "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
                    "TEST_WATCH_ROOT": str(self.root)}
        self.configure()

    def configure(self, **values):
        for filename in ("state.json", "docker.jsonl", "sleep-count", "ready"):
            (self.root / filename).unlink(missing_ok=True)
        config = {"app": APP_ID, "ollama": OLLAMA_ID, "instance": INSTANCE, **values}
        (self.root / "config.json").write_text(json.dumps(config), encoding="utf-8")

    def command(self):
        return [BASH, str(self.root / "scripts/idle-watch.sh"), str(self.root),
                str(self.bin / "docker"), APP_ID, OLLAMA_ID, INSTANCE,
                str(self.root / "ready"), "captured-docker-context"]

    def records(self):
        path = self.root / "docker.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def calls(self, operation):
        if operation in ("probe", "confirm"):
            return [record["args"] for record in self.records()
                    if record["args"][:1] == ["exec"] and record["args"][4] == operation]
        return [record["args"] for record in self.records() if record["args"][:1] == [operation]]

    def run_watch(self):
        return subprocess.run(self.command(), env=self.env, capture_output=True,
                              text=True, encoding="utf-8", timeout=15)

    def assert_stopped(self, result, count=1):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls("stop"), [["stop", "--time", "30", APP_ID, OLLAMA_ID]] * count)
        self.assertTrue(all(record["context"] == "captured-docker-context" for record in self.records()))
        self.assertTrue(all(call[1] == APP_ID for call in self.calls("probe") + self.calls("confirm")))

    def test_claim_stops_only_captured_container_ids(self):
        result = self.run_watch()
        self.assert_stopped(result)
        self.assertEqual(len(self.calls("probe")), 1)
        self.assertEqual(len(self.calls("confirm")), 1)
        self.assertEqual((self.root / "ready").read_text(), "ready\n")
        self.assertIn("Idle timeout reached", result.stdout)

    def test_busy_work_defers_stop_until_a_later_claim(self):
        self.configure(probe=[0, 0, 10])
        self.assert_stopped(self.run_watch())
        self.assertEqual(len(self.calls("probe")), 3)
        self.assertEqual(len(self.calls("confirm")), 1)

    def test_probe_errors_never_stop_containers(self):
        self.configure(probe=[1], missing_after_cycle=3)
        result = self.run_watch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls("probe")), 3)
        self.assertFalse(self.calls("confirm"))
        self.assertFalse(self.calls("stop"))
        self.assertIn("shutdown deferred", result.stdout)

    def test_stale_or_disabled_instance_does_not_stop(self):
        for status in (20, 21):
            with self.subTest(status=status):
                self.configure(probe=[status])
                result = self.run_watch()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(self.calls("confirm"))
                self.assertFalse(self.calls("stop"))

    def test_changed_container_boot_ends_old_watchdog(self):
        for service in ("app", "ollama"):
            with self.subTest(service=service):
                self.configure(probe=[0, 10], snapshots={"2": {service: {"started": "new-boot"}}})
                result = self.run_watch()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(self.calls("probe")), 1)
                self.assertFalse(self.calls("stop"))
                self.assertIn("restarted", result.stdout)

    def test_wrong_service_or_project_labels_never_stop(self):
        scenarios = ({"app": {"service": "unrelated"}},
                     {"ollama": {"service": "app"}},
                     {"app": {"project": ""}},
                     {"ollama": {"project": "other-project"}})
        for changes in scenarios:
            with self.subTest(changes=changes):
                self.configure(snapshots={"1": changes})
                result = self.run_watch()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.calls("probe"))
                self.assertFalse(self.calls("stop"))
                self.assertIn("identity mismatch", result.stdout)

    def test_changed_matching_project_labels_end_old_watchdog(self):
        self.configure(probe=[0, 10], snapshots={"2": {
            "app": {"project": "new-project"}, "ollama": {"project": "new-project"}}})
        result = self.run_watch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls("probe")), 1)
        self.assertFalse(self.calls("stop"))

    def test_stale_confirmation_cancels_owned_shutdown(self):
        self.configure(confirm=[20])
        result = self.run_watch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls("probe")), 1)
        self.assertEqual(len(self.calls("confirm")), 1)
        self.assertFalse(self.calls("stop"))

    def test_transient_confirmation_failure_retains_claim_and_retries(self):
        # Re-probing an already claimed instance would return 20 and abandon
        # shutdown. The owner must remember its successful claim across retries.
        self.configure(probe=[10, 20], confirm=[1, 10])
        self.assert_stopped(self.run_watch())
        self.assertEqual(len(self.calls("probe")), 1)
        self.assertEqual(len(self.calls("confirm")), 2)

    def test_partial_stop_retries_remaining_ollama_without_executing_stopped_app(self):
        self.configure(probe=[10, 20], stop=[1, 0], partial_stop=True)
        result = self.run_watch()
        self.assert_stopped(result, count=2)
        self.assertEqual(len(self.calls("probe")), 1)
        self.assertEqual(len(self.calls("confirm")), 1)
        self.assertIn("Could not finish stopping", result.stdout)

    @staticmethod
    def terminate_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()

    def wait_until(self, predicate, process, message):
        deadline = time.monotonic() + 5
        while not predicate():
            if process.poll() is not None or time.monotonic() > deadline:
                self.fail(message)
            time.sleep(0.01)

    def test_start_lifecycle_lock_blocks_probe_and_stop_until_released(self):
        # Hold exactly the lock acquired by the real START launcher, using a
        # pipe as a deterministic release gate. No timed assumption releases it.
        script = 'source "$1/scripts/lifecycle.sh"; acquire_lifecycle_lock "$1"; '
        script += 'trap release_lifecycle_lock EXIT; printf "locked\\n" > "$1/locked"; read -r release'
        locker = subprocess.Popen([BASH, "-c", script, "start-lock", str(self.root)],
                                  env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.terminate_process, locker)
        self.wait_until(lambda: (self.root / "locked").exists(), locker, "START failed to acquire lock")
        watcher = subprocess.Popen(self.command(), env=self.env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(self.terminate_process, watcher)
        self.wait_until(lambda: (self.root / "sleep-count").exists(), watcher,
                        "Watchdog did not attempt the held lifecycle lock")
        self.assertFalse(self.records(), "Watchdog contacted Docker while START held the lock")
        self.assertIsNone(watcher.poll())
        locker.stdin.write("release\n")
        locker.stdin.flush()
        self.assertEqual(locker.wait(timeout=5), 0)
        output, errors = watcher.communicate(timeout=10)
        result = subprocess.CompletedProcess(self.command(), watcher.returncode, output, errors)
        self.assert_stopped(result)


if __name__ == "__main__":
    unittest.main()
