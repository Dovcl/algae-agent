"""Validate the deployment before serving the unmodified UI application."""
from datetime import datetime, timezone
import hashlib
import json
import os
import secrets
import subprocess
from pathlib import Path

from bootstrap import CONFIG, model_errors, verify_resources, wait_for_ollama

VALIDATOR = Path(__file__).with_name("validate_agent.py")
VALIDATION_RECORD = ".deployment-validation.json"


def agent_validation_key() -> str:
    """Fingerprint every input of validate_agent.py.

    The full check loads all TFT checkpoints, the RAG index and the observation
    catalog. Its result depends only on the resource manifest (files are
    hash-verified against it on every start), the agent code and specs, the
    validator and the agent's installed packages and Python, so an unchanged
    fingerprint means an unchanged result.
    """
    digest = hashlib.sha256()

    def add(label: str, data: bytes) -> None:
        digest.update(label.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())

    add("resources-manifest", (CONFIG / "resources-manifest.json").read_bytes())
    add("validator", VALIDATOR.read_bytes())
    model_dir = Path(os.environ["C4_MODEL_DIR"])
    for path in sorted(p for p in model_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        add("agent:" + path.relative_to(model_dir).as_posix(), path.read_bytes())
    venv = Path(os.environ["C4_PYTHON"]).parents[1]
    add("packages", "\n".join(sorted(p.name for p in venv.glob("lib/python*/site-packages/*.dist-info"))).encode())
    config = venv / "pyvenv.cfg"
    add("python", config.read_bytes() if config.is_file() else b"")
    return digest.hexdigest()


def validate_agent_once() -> str:
    """Run the full agent check unless an identical input already passed it."""
    record = Path(os.environ.get("AGENT_LOG_DIR", "/var/log/algae-agent")) / VALIDATION_RECORD
    key = agent_validation_key()
    try:
        if json.loads(record.read_text(encoding="utf-8")).get("key") == key:
            print(json.dumps({"deployment": "agent_validation_reused", "key": key[:12]}), flush=True)
            return "reused"
    except (OSError, ValueError, AttributeError):
        pass  # Missing or unreadable record: validate again.
    # Run with the agent's independent environment, not the web environment.
    subprocess.run([os.environ["C4_PYTHON"], str(VALIDATOR)], check=True, timeout=180)
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        temporary = record.with_name(record.name + ".tmp")
        temporary.write_text(json.dumps({"key": key, "validated_at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
        os.replace(temporary, record)
    except OSError as exc:  # Without a record the next start simply validates again.
        print(json.dumps({"deployment": "agent_validation_record_unwritten", "error": str(exc)}), flush=True)
    return "validated"


def main():
    from idle import ActivityMiddleware, IdleTracker, TrackedExecutor, parse_idle_minutes, initialize_control_token
    from model_loading import ModelWarmup, configure_cpu_threads
    configure_cpu_threads()
    idle_minutes = parse_idle_minutes(os.environ.get("IDLE_SHUTDOWN_MINUTES", "30"))
    problems = verify_resources()
    if problems:
        raise RuntimeError("Invalid runtime resources: " + "; ".join(problems[:5]))
    # Compose starts the app once Ollama has started, not once it is healthy:
    # waiting here replaces Compose's 10-second first health check.
    wait_for_ollama()
    problems = model_errors()
    if problems:
        raise RuntimeError("Required models are not ready: " + "; ".join(problems))
    agent_validation = validate_agent_once()
    from app.main import app
    from app.deps import get_service
    from fastapi.responses import JSONResponse

    # Start the actual worker once. Health probes must not queue behind live inference.
    service = get_service()
    sites = service.engine.sites()
    if not sites:
        raise RuntimeError("Agent worker returned an empty site catalog")
    idle = IdleTracker(minutes=idle_minutes)
    control_token = initialize_control_token()
    service.pool = TrackedExecutor(service.pool, idle)
    warmup = ModelWarmup()
    service.before_ask = warmup.wait_for_first_question
    service.query_timeout_seconds = int(os.environ.get("ALGENT_QUERY_TIMEOUT_SECONDS", "420"))
    service.timing_profile = warmup.timing_profile
    warmup.start(service.pool)
    app.add_middleware(ActivityMiddleware, tracker=idle)

    def idle_status():
        return idle.status()

    def loading_status():
        return warmup.info

    def deployment_help():
        from fastapi.responses import HTMLResponse
        from help_page import manual_page
        manual = Path(__file__).resolve().parents[1] / "docs/사용자_매뉴얼.md"
        return HTMLResponse(manual_page(manual.read_text(encoding="utf-8")))

    from fastapi import Request

    async def idle_claim(request: Request):
        if not secrets.compare_digest(request.headers.get("x-algae-idle-token", ""), control_token):
            return JSONResponse(status_code=403, content={"error": "Host launcher authorization required"})
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            return JSONResponse(status_code=400, content={"error": "Expected JSON instance_id"})
        if not isinstance(body, dict) or not isinstance(body.get("instance_id"), str):
            return JSONResponse(status_code=400, content={"error": "Expected JSON instance_id"})
        result = idle.claim(body["instance_id"])
        if result == "claimed":
            print(json.dumps({"deployment": "idle_shutdown_claimed", "idle_minutes": idle_minutes}), flush=True)
        return {"result": result, **idle.status()}

    async def idle_activate(request: Request):
        if not secrets.compare_digest(request.headers.get("x-algae-idle-token", ""), control_token):
            return JSONResponse(status_code=403, content={"error": "Host launcher authorization required"})
        idle.activate()
        return idle.status()

    def readiness():
        if idle.status()["claimed"]:
            return JSONResponse(status_code=503, content={"ready": False, "error": "idle shutdown in progress"})
        process = service.engine.proc
        if process is None or process.poll() is not None:
            return JSONResponse(status_code=503, content={"ready": False, "error": "agent worker stopped"})
        try:
            errors = model_errors()
            if errors:
                return JSONResponse(status_code=503, content={"ready": False, "error": "; ".join(errors)})
        except (OSError, ValueError) as exc:
            return JSONResponse(status_code=503, content={"ready": False, "error": str(exc)})
        return {"ready": True, "engine": "MODEL_C4_V4", "sites": len(sites), "resources": "verified_at_startup", "models": "verified", "agent_validation": agent_validation, "warmup": warmup.info, "inference_tested": False}

    # app.main mounts / last; insert operational probe before that catch-all route.
    from fastapi.routing import APIRoute
    app.router.routes.insert(0, APIRoute("/api/deployment/help", deployment_help, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/api/deployment/warmup", loading_status, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/api/deployment/idle", idle_status, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/api/deployment/idle/claim", idle_claim, methods=["POST"]))
    app.router.routes.insert(0, APIRoute("/api/deployment/idle/activate", idle_activate, methods=["POST"]))
    app.router.routes.insert(0, APIRoute("/api/deployment/ready", readiness, methods=["GET"]))
    import uvicorn
    print(json.dumps({"deployment": "ready", "sites": len(sites)}), flush=True)
    uvicorn.run(app, host="0.0.0.0", port=8100, workers=1)


if __name__ == "__main__":
    main()
