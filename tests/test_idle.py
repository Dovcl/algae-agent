"""Idle shutdown admission races and background-task lifetimes, without Docker."""
import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment_idle", ROOT / "runtime/idle.py")
idle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(idle)
INSTANCE = "a" * 32


class Clock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class DeferredExecutor:
    def __init__(self):
        self.futures = []

    def submit(self, function, *args, **kwargs):
        future = Future()
        self.futures.append(future)
        return future


class IdleTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.tracker = idle.IdleTracker(clock=self.clock, instance_id=INSTANCE)

    def test_settings_strict_integer_range_and_disabled_value(self):
        for value, expected in ((None, 30), ("30", 30), (" 30 ", 30), (0, 0), ("0", 0), ("10080", 10080)):
            with self.subTest(value=value):
                self.assertEqual(idle.parse_idle_minutes(value), expected)
        for value in (True, False, -1, 10081, 30.0, "", "-1", "+30", "3.0", "1e3", "30;exit", "٣٠"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                idle.parse_idle_minutes(value)

    def test_due_exactly_after_thirty_minutes(self):
        self.clock.advance(1799)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")
        self.clock.advance(1)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")
        self.assertTrue(self.tracker.status()["claimed"])

    def test_disabled_never_claims(self):
        tracker = idle.IdleTracker(0, clock=self.clock, instance_id=INSTANCE)
        self.clock.advance(1000000)
        self.assertEqual(tracker.claim(INSTANCE), "disabled")
        self.assertFalse(tracker.status()["enabled"])
        self.assertTrue(tracker.begin_request())
        tracker.end_request()

    def test_active_request_blocks_and_completion_starts_full_idle_period(self):
        self.assertTrue(self.tracker.begin_request())
        self.clock.advance(3600)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")
        self.assertEqual(self.tracker.status()["idle_seconds"], 0)
        self.tracker.end_request()
        self.clock.advance(1799)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")
        self.clock.advance(1)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")

    def test_queued_tasks_and_deferred_session_close_are_tracked(self):
        executor = DeferredExecutor()
        pool = idle.TrackedExecutor(executor, self.tracker)
        question = pool.submit(lambda: None)
        deferred_close = pool.submit(lambda: None)
        self.assertEqual(self.tracker.status()["pending_tasks"], 2)
        self.clock.advance(3600)
        question.set_result(None)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")
        self.clock.advance(3600)
        deferred_close.set_result(None)
        self.assertEqual(self.tracker.status()["pending_tasks"], 0)
        self.assertEqual(self.tracker.status()["idle_seconds"], 0)
        self.clock.advance(1800)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")

    def test_failed_and_cancelled_tasks_release_tracking_once(self):
        pool = idle.TrackedExecutor(DeferredExecutor(), self.tracker)
        failed = pool.submit(lambda: None)
        cancelled = pool.submit(lambda: None)
        self.clock.advance(2000)
        failed.set_exception(RuntimeError("engine failed"))
        self.assertEqual(self.tracker.status()["pending_tasks"], 1)
        self.assertTrue(cancelled.cancel())
        self.assertEqual(self.tracker.status()["pending_tasks"], 0)
        self.assertEqual(self.tracker.status()["idle_seconds"], 0)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")

    def test_executor_submit_failure_rolls_back_pending_count(self):
        class ClosedExecutor:
            def submit(self, *args, **kwargs):
                raise RuntimeError("executor closed")

        pool = idle.TrackedExecutor(ClosedExecutor(), self.tracker)
        with self.assertRaisesRegex(RuntimeError, "executor closed"):
            pool.submit(lambda: None)
        self.assertEqual(self.tracker.status()["pending_tasks"], 0)

    def test_long_real_worker_continues_after_http_finishes(self):
        started, finish, accounted = threading.Event(), threading.Event(), threading.Event()

        def job():
            started.set()
            if not finish.wait(5):
                raise RuntimeError("test worker timeout")

        executor = ThreadPoolExecutor(max_workers=1)
        pool = idle.TrackedExecutor(executor, self.tracker)
        try:
            self.tracker.begin_request()
            future = pool.submit(job)
            future.add_done_callback(lambda unused: accounted.set())
            self.tracker.end_request()
            self.assertTrue(started.wait(2))
            self.clock.advance(7200)
            self.assertEqual(self.tracker.claim(INSTANCE), "busy")
            finish.set()
            self.assertTrue(accounted.wait(2))
            future.result(timeout=2)
            self.assertEqual(self.tracker.status()["pending_tasks"], 0)
            self.assertEqual(self.tracker.status()["idle_seconds"], 0)
        finally:
            finish.set()
            pool.shutdown(wait=True)

    def test_only_one_claim_wins_and_freezes_new_work(self):
        self.clock.advance(1800)
        barrier = threading.Barrier(8)

        def claim():
            barrier.wait(timeout=5)
            return self.tracker.claim(INSTANCE)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda unused: claim(), range(8)))
        self.assertEqual(results.count("claimed"), 1)
        self.assertEqual(results.count("already_claimed"), 7)
        self.assertFalse(self.tracker.begin_request())
        executor = DeferredExecutor()
        with self.assertRaises(idle.IdleShutdownClaimed):
            idle.TrackedExecutor(executor, self.tracker).submit(lambda: None)
        self.assertEqual(executor.futures, [])

    def test_old_process_instance_cannot_claim_new_process(self):
        self.clock.advance(1800)
        self.assertEqual(self.tracker.claim("b" * 32), "stale")
        self.assertFalse(self.tracker.status()["claimed"])
        self.assertNotEqual(idle.IdleTracker().instance_id, idle.IdleTracker().instance_id)

    def test_activate_recovers_claimed_process_and_invalidates_old_watcher(self):
        self.clock.advance(1800)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")
        state = self.tracker.activate()
        self.assertNotEqual(state["instance_id"], INSTANCE)
        self.assertEqual(idle.valid_instance(state["instance_id"]), state["instance_id"])
        self.assertFalse(state["claimed"])
        self.assertEqual(state["idle_seconds"], 0)
        self.assertEqual(self.tracker.claim(INSTANCE), "stale")
        self.assertTrue(self.tracker.begin_request())
        self.tracker.end_request()

    def test_activate_preserves_inflight_work_and_restarts_idle_period(self):
        self.tracker.begin_request()
        self.tracker.task_started()
        self.clock.advance(3600)
        state = self.tracker.activate()
        new_instance = state["instance_id"]
        self.assertEqual((state["active_requests"], state["pending_tasks"]), (1, 1))
        self.assertEqual(self.tracker.claim(INSTANCE), "stale")
        self.clock.advance(3600)
        self.assertEqual(self.tracker.claim(new_instance), "busy")
        self.tracker.end_request()
        self.tracker.task_finished()
        self.clock.advance(1799)
        self.assertEqual(self.tracker.claim(new_instance), "busy")
        self.clock.advance(1)
        self.assertEqual(self.tracker.claim(new_instance), "claimed")

    async def call_app(self, path, app, scope_type="http"):
        sent = []

        async def receive():
            return {"type": "http.disconnect"}

        async def send(event):
            sent.append(event)

        middleware = idle.ActivityMiddleware(app, self.tracker)
        await middleware({"type": scope_type, "path": path, "method": "GET"}, receive, send)
        return sent

    def test_health_readiness_idle_and_job_polling_do_not_extend_deadline(self):
        async def app(scope, receive, send):
            self.assertEqual(self.tracker.status()["active_requests"], 0)
            self.clock.advance(10)
            await send({"type": "http.response.start", "status": 200})

        self.clock.advance(1740)
        for path in ("/api/health", "/api/health/", "/api/deployment/ready", "/api/deployment/idle",
                     "/api/jobs/job_123", "/assets/app.js"):
            asyncio.run(self.call_app(path, app))
        self.assertEqual(self.tracker.status()["idle_seconds"], 1800)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")

    def test_meaningful_ui_and_api_activity_extends_deadline(self):
        async def app(scope, receive, send):
            self.assertEqual(self.tracker.status()["active_requests"], 1)
            self.clock.advance(2)
            await send({"type": "http.response.start", "status": 200})

        for path in ("/", "/index.html", "/api/sessions", "/api/sessions/1/messages",
                     "/api/catalog/sites", "/api/responses/1/evidence"):
            self.clock.advance(1799)
            asyncio.run(self.call_app(path, app))
            self.assertEqual(self.tracker.status()["active_requests"], 0)
            self.assertEqual(self.tracker.status()["idle_seconds"], 0)
            self.assertEqual(self.tracker.claim(INSTANCE), "busy")

    def test_browser_disconnect_does_not_remove_background_job_protection(self):
        executor = DeferredExecutor()
        pool = idle.TrackedExecutor(executor, self.tracker)

        async def app(scope, receive, send):
            pool.submit(lambda: None)
            raise ConnectionError("browser disconnected")

        with self.assertRaises(ConnectionError):
            asyncio.run(self.call_app("/api/sessions/1/messages", app))
        self.assertEqual(self.tracker.status()["active_requests"], 0)
        self.clock.advance(5000)
        self.assertEqual(self.tracker.claim(INSTANCE), "busy")
        executor.futures[0].set_result(None)
        self.assertEqual(self.tracker.status()["idle_seconds"], 0)

    def test_claimed_rejects_meaningful_requests_but_allows_monitor_confirmation(self):
        called = []

        async def app(scope, receive, send):
            called.append(scope["path"])
            await send({"type": "http.response.start", "status": 200})

        self.clock.advance(1800)
        self.assertEqual(self.tracker.claim(INSTANCE), "claimed")
        for path in ("/", "/api/sessions", "/api/sessions/1/messages"):
            events = asyncio.run(self.call_app(path, app))
            self.assertEqual(events[0]["status"], 503)
        self.assertEqual(called, [])
        events = asyncio.run(self.call_app("/api/deployment/idle", app))
        self.assertEqual(events[0]["status"], 200)
        self.assertEqual(self.tracker.status()["active_requests"], 0)

    def test_lifespan_events_are_passed_through(self):
        called = []

        async def app(scope, receive, send):
            called.append(scope["type"])

        asyncio.run(self.call_app("/", app, "lifespan"))
        self.assertEqual(called, ["lifespan"])
        self.assertEqual(self.tracker.status()["active_requests"], 0)

    def test_cli_instance_and_probe_result_codes(self):
        stream = io.StringIO()
        with patch.object(idle, "http_json", return_value={"instance_id": INSTANCE}), contextlib.redirect_stdout(stream):
            self.assertEqual(idle.main(["instance"]), 0)
        self.assertEqual(stream.getvalue(), INSTANCE + "\n")
        stream = io.StringIO()
        with patch.object(idle, "http_json", return_value={"instance_id": INSTANCE}) as request, contextlib.redirect_stdout(stream):
            self.assertEqual(idle.main(["activate"]), 0)
            request.assert_called_once_with("POST", "/api/deployment/idle/activate")
        self.assertEqual(stream.getvalue(), INSTANCE + "\n")
        for result, expected in (("claimed", 10), ("busy", 0), ("stale", 20), ("already_claimed", 20), ("disabled", 21)):
            with self.subTest(result=result), patch.object(idle, "http_json", return_value={"result": result}) as request:
                self.assertEqual(idle.main(["probe", "--instance", INSTANCE]), expected)
                request.assert_called_once_with("POST", "/api/deployment/idle/claim", {"instance_id": INSTANCE})

    def test_cli_confirm_requires_same_instance_and_claim(self):
        for response, expected in (({"instance_id": INSTANCE, "claimed": True}, 10),
                                   ({"instance_id": "b" * 32, "claimed": True}, 20),
                                   ({"instance_id": INSTANCE, "claimed": False}, 20),
                                   ({"instance_id": INSTANCE, "claimed": "true"}, 20)):
            with self.subTest(response=response), patch.object(idle, "http_json", return_value=response):
                self.assertEqual(idle.main(["confirm", "--instance", INSTANCE]), expected)

    def test_cli_network_or_bad_response_fails_without_claim_success(self):
        errors = io.StringIO()
        with patch.object(idle, "http_json", side_effect=urllib.error.URLError("unreachable")), contextlib.redirect_stderr(errors):
            self.assertEqual(idle.main(["probe", "--instance", INSTANCE]), 1)
        self.assertIn("status/logs", errors.getvalue())
        for result in ("unknown", {"claimed": True}, None):
            with self.subTest(result=result), patch.object(idle, "http_json", return_value={"result": result}), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(idle.main(["probe", "--instance", INSTANCE]), 1)
        with patch.object(idle, "http_json", return_value={"instance_id": "invalid"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(idle.main(["instance"]), 1)

    def test_control_token_is_private_atomic_and_not_in_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "control.token"  # macOS: /var -> /private/var
            with patch.dict(os.environ, {"ALGAE_IDLE_TOKEN_FILE": str(path)}):
                first = idle.initialize_control_token()
                self.assertRegex(first, r"^[a-f0-9]{64}$")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(idle.read_control_token(), first)
                second = idle.initialize_control_token()
                self.assertNotEqual(first, second)
                self.assertEqual(idle.read_control_token(), second)
                self.assertEqual([p.name for p in Path(directory).iterdir()], ["control.token"])
                self.assertNotIn(second, str(self.tracker.status()))

    def test_control_token_rejects_symlink_and_open_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()  # macOS: /var -> /private/var
            outside = parent / "outside"
            outside.write_text("preserve", encoding="ascii")
            path = parent / "control.token"
            try:
                path.symlink_to(outside)
            except OSError as exc:
                self.skipTest(f"Symlinks unavailable: {exc}")
            with patch.dict(os.environ, {"ALGAE_IDLE_TOKEN_FILE": str(path)}):
                with self.assertRaisesRegex(ValueError, "symlink"):
                    idle.initialize_control_token()
                with self.assertRaisesRegex(ValueError, "symlink"):
                    idle.read_control_token()
                self.assertEqual(outside.read_text(), "preserve")
                path.unlink()
                idle.initialize_control_token()
                path.chmod(0o644)
                with self.assertRaisesRegex(ValueError, "0600"):
                    idle.read_control_token()

    def test_post_requests_use_private_token_and_local_proxy_bypass(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "control.token"  # macOS: /var -> /private/var
            with patch.dict(os.environ, {"ALGAE_IDLE_TOKEN_FILE": str(path)}):
                token = idle.initialize_control_token()
                with patch.object(idle.urllib.request, "build_opener") as build:
                    build.return_value.open.return_value = io.BytesIO(b'{"result":"busy"}')
                    self.assertEqual(idle.http_json("POST", "/api/deployment/idle/claim", {"instance_id": INSTANCE}), {"result": "busy"})
                    request = build.return_value.open.call_args.args[0]
                    self.assertEqual(request.get_header(idle.CONTROL_HEADER.capitalize()), token)
                    self.assertEqual(request.full_url, "http://127.0.0.1:8100/api/deployment/idle/claim")
                    self.assertEqual(build.return_value.open.call_args.kwargs["timeout"], 5)
                    self.assertEqual(build.call_args.args[0].proxies, {})

    def test_read_only_requests_do_not_require_control_token(self):
        with patch.object(idle, "read_control_token", side_effect=AssertionError("token must not be read")):
            with patch.object(idle.urllib.request, "build_opener") as build:
                build.return_value.open.return_value = io.BytesIO(b'{"claimed":false}')
                self.assertEqual(idle.http_json("GET", "/api/deployment/idle"), {"claimed": False})


if __name__ == "__main__":
    unittest.main()
