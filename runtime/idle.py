"""Track real work and atomically admit idle shutdown; Docker stays on the host."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
from typing import Callable
import urllib.request
import uuid


MAX_IDLE_MINUTES = 10080
BASE_URL = "http://127.0.0.1:8100"
CONTROL_HEADER = "X-Algae-Idle-Token"
DEFAULT_TOKEN_FILE = "/tmp/algae-idle-control.token"


def parse_idle_minutes(value=None) -> int:
    if value is None:
        return 30
    if isinstance(value, bool):
        raise ValueError("IDLE_SHUTDOWN_MINUTES must be an integer from 0 to 10080 (0 disables it).")
    if isinstance(value, int):
        minutes = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        minutes = int(value.strip())
    else:
        raise ValueError("IDLE_SHUTDOWN_MINUTES must be an integer from 0 to 10080 (0 disables it).")
    if not 0 <= minutes <= MAX_IDLE_MINUTES:
        raise ValueError("IDLE_SHUTDOWN_MINUTES must be an integer from 0 to 10080 (0 disables it).")
    return minutes


def valid_instance(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise ValueError("Expected a deployment instance ID containing 32 lowercase hexadecimal characters.")
    return value


def token_path() -> Path:
    path = Path(os.environ.get("ALGAE_IDLE_TOKEN_FILE", DEFAULT_TOKEN_FILE)).absolute()
    for component in (path, *path.parents):
        if component.is_symlink():
            raise ValueError("Idle control token paths must not contain symlinks.")
    if path.exists() and not path.is_file():
        raise ValueError("Idle control token must be a regular file.")
    return path


def initialize_control_token() -> str:
    """Private container-local control credential; never expose it through HTTP."""
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    token_path()  # Recheck after creating parents; a preexisting symlink is never followed.
    token = secrets.token_hex(32)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".algae-idle-control-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(token + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return token


def read_control_token() -> str:
    path = token_path()
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "r", encoding="ascii") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_size > 128:
            raise ValueError("Idle control token must be a private regular file with mode 0600.")
        token = stream.read(129).strip()
    if re.fullmatch(r"[a-f0-9]{64}", token) is None:
        raise ValueError("Idle control token is invalid; start the deployment again.")
    return token


class IdleShutdownClaimed(RuntimeError):
    """A host watcher owns the shutdown claim, so new work cannot be admitted."""


class IdleTracker:
    def __init__(self, minutes=30, *, clock: Callable[[], float] = time.monotonic,
                 instance_id: str | None = None):
        self.minutes = parse_idle_minutes(minutes)
        self.instance_id = valid_instance(instance_id) if instance_id is not None else uuid.uuid4().hex
        self.clock = clock
        self.lock = threading.RLock()
        self.last_activity = clock()
        self.active_requests = 0
        self.pending_tasks = 0
        self.claimed = False

    def begin_request(self) -> bool:
        with self.lock:
            if self.claimed:
                return False
            self.active_requests += 1
            self.last_activity = self.clock()
            return True

    def end_request(self) -> None:
        with self.lock:
            if self.active_requests <= 0:
                raise RuntimeError("Unbalanced idle request tracking.")
            self.active_requests -= 1
            self.last_activity = self.clock()

    def task_started(self) -> None:
        with self.lock:
            if self.claimed:
                raise IdleShutdownClaimed("Deployment is shutting down after inactivity; start it again to continue.")
            self.pending_tasks += 1
            self.last_activity = self.clock()

    def task_finished(self) -> None:
        with self.lock:
            if self.pending_tasks <= 0:
                raise RuntimeError("Unbalanced idle background-task tracking.")
            self.pending_tasks -= 1
            # A long-running task gets the entire idle period after completion.
            self.last_activity = self.clock()

    def status(self) -> dict:
        with self.lock:
            idle = 0.0 if self.active_requests or self.pending_tasks else max(0.0, self.clock() - self.last_activity)
            return {"instance_id": self.instance_id, "enabled": self.minutes != 0,
                    "idle_minutes": self.minutes, "idle_seconds": idle,
                    "active_requests": self.active_requests, "pending_tasks": self.pending_tasks,
                    "claimed": self.claimed}

    def activate(self) -> dict:
        """Explicit START re-arms this process and invalidates every older watcher."""
        with self.lock:
            self.instance_id = uuid.uuid4().hex
            self.claimed = False
            self.last_activity = self.clock()
            return self.status()

    def claim(self, instance_id: str) -> str:
        with self.lock:
            if instance_id != self.instance_id:
                return "stale"
            if self.claimed:
                return "already_claimed"
            if self.minutes == 0:
                return "disabled"
            if (self.active_requests or self.pending_tasks
                    or self.clock() - self.last_activity < self.minutes * 60):
                return "busy"
            # No new meaningful HTTP request or background task can cross this
            # transition. Only the watcher with the successful result may stop.
            self.claimed = True
            return "claimed"


class TrackedExecutor:
    """Wrap public Executor.submit so queued jobs and deferred closes both count."""
    def __init__(self, executor, tracker: IdleTracker):
        self.executor = executor
        self.tracker = tracker

    def submit(self, function, /, *args, **kwargs):
        self.tracker.task_started()
        try:
            future = self.executor.submit(function, *args, **kwargs)
        except BaseException:
            self.tracker.task_finished()
            raise
        future.add_done_callback(lambda completed: self.tracker.task_finished())
        return future

    def __getattr__(self, name):
        return getattr(self.executor, name)


def meaningful_path(path: str) -> bool:
    if path in {"/", "/index.html"}:
        return True
    if not path.startswith("/api/"):
        return False
    stripped = path.rstrip("/")
    if stripped == "/api/health":
        return False
    return not any(stripped == prefix or path.startswith(prefix + "/")
                   for prefix in ("/api/deployment", "/api/jobs"))


class ActivityMiddleware:
    """ASGI request accounting, including completion/disconnect/error cleanup."""
    def __init__(self, app, tracker: IdleTracker):
        self.app = app
        self.tracker = tracker

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not meaningful_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        if not self.tracker.begin_request():
            body = json.dumps({"detail": "사용이 없어 자동 종료 중입니다. 실행 파일로 다시 시작한 뒤 이용하세요."},
                              ensure_ascii=False).encode("utf-8")
            await send({"type": "http.response.start", "status": 503,
                        "headers": [(b"content-type", b"application/json; charset=utf-8"),
                                    (b"content-length", str(len(body)).encode("ascii"))]})
            await send({"type": "http.response.body", "body": body})
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.tracker.end_request()


def http_json(method: str, path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if method == "POST":
        headers[CONTROL_HEADER] = read_control_token()
    request = urllib.request.Request(BASE_URL + path, data=data, method=method,
                                     headers=headers)
    # Local container traffic must not be redirected through an inherited proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise ValueError("Idle endpoint returned an invalid JSON object.")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("instance")
    commands.add_parser("activate")
    for name in ("probe", "confirm"):
        command = commands.add_parser(name)
        command.add_argument("--instance", required=True, type=valid_instance)
    args = parser.parse_args(argv)
    try:
        if args.action in {"instance", "activate"}:
            state = (http_json("POST", "/api/deployment/idle/activate") if args.action == "activate"
                     else http_json("GET", "/api/deployment/idle"))
            print(valid_instance(state.get("instance_id")))
            return 0
        if args.action == "confirm":
            state = http_json("GET", "/api/deployment/idle")
            return 10 if state.get("instance_id") == args.instance and state.get("claimed") is True else 20
        response = http_json("POST", "/api/deployment/idle/claim", {"instance_id": args.instance})
        result = response.get("result")
        codes = {"claimed": 10, "busy": 0, "stale": 20, "already_claimed": 20, "disabled": 21}
        if not isinstance(result, str) or result not in codes:
            raise ValueError("Idle claim endpoint returned an unknown result.")
        return codes[result]
    except (OSError, ValueError) as exc:
        print(f"Idle monitor request failed: {exc}. Check deployment status/logs before retrying.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
