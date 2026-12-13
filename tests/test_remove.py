"""Run both removal launchers in a temporary installation against a recording fake Docker."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "algae-agent"
BASH = shutil.which("bash") if os.name != "nt" else None
PWSH = shutil.which("powershell.exe") or shutil.which("pwsh")
if not PWSH and (ROOT / ".runtime/powershell-7.4.13/pwsh").is_file():
    PWSH = str(ROOT / ".runtime/powershell-7.4.13/pwsh")

MOCK = r'''
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
log = Path(os.environ["REMOVE_TEST_LOG"])
history = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
with log.open("a") as f:
    print(json.dumps(args), file=f)
root = os.environ["REMOVE_TEST_ROOT"]
project = "algae-agent"
if args[0] == "compose":
    assert args[1:5] == ["--project-directory",root,"--env-file",str(Path(root) / ".env")], args
    op = args[7:]
    if op == ["config"]:
        print("name: "+project)
    elif op == ["config","--format","json"]:
        print(json.dumps({"name":project}))
    else:
        assert op in (["ps","-a"], ["down"]), args
elif args[0] == "ps":
    assert args == ["ps","-aq","--filter","label=com.docker.compose.project="+project]
    print("container1")
elif args[0] == "inspect":
    n = sum(line[0] == "inspect" for line in history)
    which = os.environ["REMOVE_TEST_OWNER"]
    owner = root if which == "local" or (which == "changed" and n == 0) else root+"-different"
    if args == ["inspect","container1"]:
        print(json.dumps([{"Config":{"Labels":{"com.docker.compose.project.working_dir":owner}}}]))
    else:
        assert args[1:3] == ["-f",'{{index .Config.Labels "com.docker.compose.project.working_dir"}}']
        print(owner)
elif args[:2] == ["volume","ls"]:
    role = args[6].split("=")[-1]
    assert role in ("ollama-models","agent-logs")
    assert args == ["volume","ls","-q","--filter","label=com.docker.compose.project="+project,
                    "--filter","label=com.docker.compose.volume="+role]
    print(project+"_"+role)
    print("some-other-volume-with-matching-role")
elif args == ["system","df","-v"]:
    print(project+"_ollama-models 1 5GB")
elif args[:2] == ["volume","rm"]:
    assert len(args) == 3
else:
    raise SystemExit("unexpected fake Docker command: "+repr(args))
'''


class RemoveTests(unittest.TestCase):
    def exercise(self, shell, executable):
        scenarios = (
            ("cancel", "\n", "local", False, True, []),
            ("keep", "1\n", "local", True, True, []),
            ("wrong confirmation", "2\nsomething-else\n", "local", False, True, []),
            ("purge", "2\nalgae-agent\n", "local", True, True, [PROJECT+"_ollama-models", PROJECT+"_agent-logs"]),
            ("foreign installation", "2\nalgae-agent\n", "foreign", False, False, []),
            ("ownership changes before confirmation", "2\nalgae-agent\n", "changed", False, False, []),
        )
        for name, answers, owner, down, success, removed in scenarios:
            with self.subTest(shell=shell, scenario=name), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory).resolve()  # macOS: /var -> /private/var
                root = folder / "app root"
                scripts = root / "scripts"
                scripts.mkdir(parents=True)
                (root / ".env").touch()
                for filename in ("remove.sh","remove.ps1","lifecycle.sh","windows-idle.ps1"):
                    shutil.copy(ROOT / "scripts" / filename, scripts / filename)
                mock = folder / "fake-docker.py"
                mock.write_text(MOCK, encoding="utf-8")
                log = folder / "calls.jsonl"
                env = {**os.environ, "REMOVE_TEST_ROOT": str(root.resolve()), "REMOVE_TEST_LOG": str(log),
                       "REMOVE_TEST_OWNER":owner, "REMOVE_TEST_PYTHON":sys.executable,
                       "REMOVE_TEST_SCRIPT":str(mock), "DOCKER_HOST":"tcp://127.0.0.1:1", "DOCKER_CONTEXT":""}
                if shell == "bash":
                    fake = folder / "docker"
                    fake.write_text('#!/bin/sh\nexec "$REMOVE_TEST_PYTHON" "$REMOVE_TEST_SCRIPT" "$@"\n')
                    fake.chmod(0o755)
                    env["PATH"] = str(folder) + os.pathsep + env["PATH"]
                    command = [executable, str(scripts / "remove.sh")]
                else:
                    # Function lookup precedes native command lookup; run real Read-Host against stdin.
                    env["REMOVE_TEST_SUBJECT"] = str(scripts / "remove.ps1")
                    driver = "function docker { & $env:REMOVE_TEST_PYTHON $env:REMOVE_TEST_SCRIPT @args }; & $env:REMOVE_TEST_SUBJECT"
                    command = [executable, "-NoProfile", "-NoLogo", "-Command", driver]
                result = subprocess.run(command, input=answers, cwd=folder, env=env, timeout=30,
                                        capture_output=True, encoding="utf-8", errors="replace")
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual(any(args[0] == "compose" and args[-1] == "down" for args in calls), down)
                self.assertEqual([args[2] for args in calls if args[:2] == ["volume","rm"]], removed)

    @unittest.skipUnless(BASH, "requires Bash")
    def test_bash_removal(self):
        self.exercise("bash", BASH)

    @unittest.skipUnless(PWSH, "requires PowerShell")
    def test_powershell_removal(self):
        self.exercise("powershell", PWSH)

    def test_launcher_encodings(self):
        self.assertTrue((ROOT / "scripts/remove.ps1").read_bytes().startswith(b"\xef\xbb\xbf"))
        bat = (ROOT / "REMOVE.bat").read_bytes()
        self.assertIn(b"\r\n", bat)
        self.assertNotIn(b"\n", bat.replace(b"\r\n", b""))


if __name__ == "__main__":
    unittest.main()
