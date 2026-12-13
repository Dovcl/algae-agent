"""Run the deployed FastAPI wiring with real service queues and a fake engine."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("uvicorn"),
                     "Install API requirements to run the actual FastAPI integration test")
class IdleAPITests(unittest.TestCase):
    def test_real_routes_track_jobs_authenticate_control_and_rearm(self):
        sys.path.insert(0, str(ROOT / "vendor/ui/backend"))
        sys.path.insert(0, str(ROOT / "runtime"))
        self.addCleanup(lambda: sys.path.remove(str(ROOT / "runtime")))
        self.addCleanup(lambda: sys.path.remove(str(ROOT / "vendor/ui/backend")))
        import idle
        import serve
        import app.deps
        from app.engine.base import EngineError

        clock = [100.0]
        tracker = idle.IdleTracker(clock=lambda: clock[0])
        started, finish = threading.Event(), threading.Event()

        class Engine:
            name = "c4"
            proc = SimpleNamespace(poll=lambda: None)

            def sites(self):
                return [{"code": "TEST"}]

            def open(self, session):
                pass

            def close(self, session):
                pass

            def ask_with_deadline(self, session, message, progress, deadline):
                if deadline <= time.monotonic():
                    raise AssertionError("Received a deadline that has already expired")
                started.set()
                if not finish.wait(5):
                    raise RuntimeError("Test job was not released")
                raise EngineError("engine_error", "Deliberate test failure, no LLM called")

        async def request(app, method, path, body=None, token=None):
            data = b"" if body is None else json.dumps(body).encode()
            headers = [(b"content-type", b"application/json")]
            if token:
                headers.append((b"x-algae-idle-token", token.encode()))
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                     "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
                     "query_string": b"", "root_path": "", "headers": headers,
                     "client": ("127.0.0.1", 12000), "server": ("127.0.0.1", 8100)}
            events = []

            async def receive():
                return {"type": "http.request", "body": data, "more_body": False}

            async def send(event):
                events.append(event)

            await app(scope, receive, send)
            start = next(e for e in events if e["type"] == "http.response.start")
            payload = b"".join(e.get("body", b"") for e in events if e["type"] == "http.response.body")
            if dict(start["headers"]).get(b"content-type", b"").startswith(b"text/html"):
                return start["status"], payload.decode("utf-8")
            return start["status"], json.loads(payload) if payload else None

        def exercise(app, **kwargs):
            async def sequence():
                token = idle.read_control_token()
                original = tracker.instance_id
                self.assertEqual((await request(app, "POST", "/api/deployment/idle/activate"))[0], 403)
                self.assertEqual(tracker.instance_id, original)
                status, activated = await request(app, "POST", "/api/deployment/idle/activate", token=token)
                self.assertEqual(status, 200)
                instance = activated["instance_id"]
                self.assertNotEqual(instance, original)
                self.assertNotIn(token, json.dumps(activated))
                self.assertEqual((await request(app, "GET", "/api/deployment/ready"))[0], 200)
                self.assertEqual((await request(app, "GET", "/api/deployment/warmup"))[1]["status"], "disabled")
                status, manual = await request(app, "GET", "/api/deployment/help")
                self.assertEqual(status, 200)
                self.assertIn("<h1>사용자 매뉴얼</h1>", manual)
                self.assertNotIn("\n## ", manual)
                status, session = await request(app, "POST", "/api/sessions")
                self.assertEqual(status, 201)
                status, job = await request(app, "POST", f"/api/sessions/{session['session_id']}/messages",
                                            {"message": "test", "client_message_id": "one"})
                self.assertEqual(status, 202)
                self.assertTrue(started.wait(2))
                clock[0] += 3600
                claim = {"instance_id": instance}
                status, state = await request(app, "POST", "/api/deployment/idle/claim", claim, token)
                self.assertEqual(state["result"], "busy")
                self.assertEqual(state["pending_tasks"], 1)
                finish.set()
                deadline = time.monotonic() + 3
                while tracker.status()["pending_tasks"]:
                    if time.monotonic() > deadline:
                        self.fail("Background job accounting did not finish")
                    await asyncio.sleep(0.01)
                clock[0] += 1800
                self.assertEqual((await request(app, "GET", f"/api/jobs/{job['job_id']}"))[0], 200)
                self.assertEqual((await request(app, "GET", "/api/deployment/ready"))[0], 200)
                self.assertEqual((await request(app, "POST", "/api/deployment/idle/claim", claim))[0], 403)
                self.assertFalse(tracker.status()["claimed"])
                status, state = await request(app, "POST", "/api/deployment/idle/claim", claim, token)
                self.assertEqual(state["result"], "claimed")
                self.assertEqual((await request(app, "POST", "/api/sessions"))[0], 503)
                self.assertEqual((await request(app, "GET", "/api/deployment/ready"))[0], 503)
                status, recovered = await request(app, "POST", "/api/deployment/idle/activate", token=token)
                self.assertEqual(status, 200)
                self.assertFalse(recovered["claimed"])
                self.assertNotEqual(recovered["instance_id"], instance)
                self.assertEqual((await request(app, "POST", "/api/deployment/idle/claim", claim, token))[1]["result"], "stale")
                self.assertEqual((await request(app, "POST", "/api/sessions"))[0], 201)
            asyncio.run(sequence())

        app.deps.get_service.cache_clear()
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "ALGAE_IDLE_TOKEN_FILE": str(Path(temp) / "control.token"),
            "IDLE_SHUTDOWN_MINUTES": "30", "C4_PYTHON": sys.executable, "ALGENT_WARMUP": "0",
        }), patch("bootstrap.verify_resources", return_value=[]), patch("bootstrap.model_errors", return_value=[]), \
                patch("serve.verify_resources", return_value=[]), patch("serve.model_errors", return_value=[]), \
                patch("serve.subprocess.run"), patch("serve.wait_for_ollama", return_value={}), \
                patch("serve.validate_agent_once", return_value="validated"), \
                patch("app.deps.make_engine", return_value=Engine()), \
                patch("idle.IdleTracker", return_value=tracker), patch("uvicorn.run", side_effect=exercise):
            try:
                serve.main()
            finally:
                finish.set()
                app.deps.get_service().pool.shutdown(wait=True)
                app.deps.get_service.cache_clear()


if __name__ == "__main__":
    unittest.main()
