"""대화 세션, 작업 큐, 응답별 근거 저장.

인수인계서 8장의 원칙을 코드로 옮긴 곳이다.
- 대화마다 엔진 상태 하나. 같은 대화의 질문은 순차 실행 (세션 잠금).
- ask()는 동기 호출이라 작업자 스레드에서 돌리고, 화면은 job 상태를 조회한다.
- 근거는 응답 직후 response_id에 묶어 저장한다 (last_response에 의존하지 않음).
- 같은 client_message_id를 다시 보내면 새로 실행하지 않고 기존 job을 돌려준다.
"""

import os
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

from app.engine.base import DeadlineEngine, Engine, EngineError, EngineReply, Progress
from app.timing import TimingHistory

SCHEMA_VERSION = "app-draft-1"
ERROR_TEXT = {
    "llm_unavailable": "언어모델 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
    "llm_timeout": "모델 응답 시간을 초과했습니다. 잠시 후 다시 시도해 주세요.",
    "model_memory": "모델을 실행할 메모리가 부족합니다. 실행 창에서 메모리 안내를 확인해 주세요.",
    "worker_down": "엔진 작업자가 응답하지 않습니다. 관리자에게 알려 주세요.",
    "engine_error": "요청을 처리하는 중 오류가 났습니다.",
}


def now() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


@dataclass
class Session:
    id: str
    created_at: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    jobs_by_client_id: dict[str, str] = field(default_factory=dict)
    closed: bool = False


@dataclass
class Job:
    id: str
    session_id: str
    message: str
    client_message_id: str
    status: str = "queued"  # queued / running / completed / failed
    progress: str = "엔진 작업을 기다리는 중…"
    started_at: str | None = None
    stage_started_at: str | None = None
    last_activity_at: str | None = None
    expected_seconds: tuple[int, int] | None = None
    model_cold_at_start: bool | None = None
    response_id: str | None = None
    error: dict[str, str] | None = None
    created_at: str = field(default_factory=now)
    finished_at: str | None = None


TIMED_GENERATION = (
    "generated",
    "constrained_generation",
    "reviewed_structured",
    "unverified",
    "partial_response",
)


def result_status(reply: EngineReply) -> str:
    """엔진 응답을 화면이 구분할 결과 상태 하나로 정한다.

    job_status(작업 완료)와 다르다. 작업이 completed여도 결과는 clarify일 수 있다.
    """
    if reply["record_status"]:
        return reply["record_status"]  # answered / partial / unavailable
    if reply["intent"] == "control":
        return "info"
    return reply["intent"]  # clarify / out_of_scope / unsupported / ...


class Service:
    def __init__(self, engine: Engine, workers: int = 4):
        self.engine = engine
        self.instance_id = uuid.uuid4().hex
        self.before_ask: Callable[[Progress, float | None], None] | None = None
        self.query_timeout_seconds: float | None = None
        self.timing_profile: Callable[[], str | None] | None = None
        self.timings = TimingHistory(os.environ.get("AGENT_LOG_DIR"))
        self.question_lock = threading.Lock() if engine.name == "c4" else None
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="engine")
        self.lock = threading.Lock()
        self.sessions: dict[str, Session] = {}
        self.jobs: dict[str, Job] = {}
        self.responses: dict[str, dict[str, Any]] = {}

    # --- 세션 -----------------------------------------------------------------
    def create_session(self) -> Session:
        s = Session(id=new_id("ses"), created_at=now())
        self.engine.open(s.id)
        with self.lock:
            self.sessions[s.id] = s
        return s

    def get_session(self, session_id: str) -> Session | None:
        s = self.sessions.get(session_id)
        return s if s and not s.closed else None

    def close_session(self, session_id: str) -> bool:
        s = self.get_session(session_id)
        if not s:
            return False
        s.closed = True
        # 실행 중인 질문이 끝난 뒤 엔진 상태를 지운다.
        self.pool.submit(self._close_after, s)
        return True

    def _close_after(self, s: Session) -> None:
        with s.lock:
            self.engine.close(s.id)

    # --- 메시지 → 작업 -----------------------------------------------------------
    def submit(self, s: Session, message: str, client_message_id: str) -> tuple[Job, bool]:
        """작업을 등록한다. 두 번째 값은 새로 만든 작업인지 여부."""
        with self.lock:
            existing = s.jobs_by_client_id.get(client_message_id)
            if existing:
                return self.jobs[existing], False
            job = Job(id=new_id("job"), session_id=s.id, message=message, client_message_id=client_message_id)
            self.jobs[job.id] = job
            s.jobs_by_client_id[client_message_id] = job.id
        self.pool.submit(self._run, s, job)
        return job, True

    def _run(self, s: Session, job: Job) -> None:
        with s.lock, self.question_lock or nullcontext():  # C4는 공유 작업자 한 개에서 실행한다.
            if s.closed:
                job.status = "failed"
                job.error = {"kind": "session_closed", "message": "대화가 종료되었습니다."}
                job.finished_at = now()
                return
            started = time.monotonic()
            deadline = started + self.query_timeout_seconds if self.query_timeout_seconds is not None else None
            job.started_at = now()
            job.status = "running"
            timing_key = None
            profile = None

            def progress(message: str) -> None:
                nonlocal timing_key
                if message.startswith("요청 작업: "):
                    tasks = sorted(set(message.removeprefix("요청 작업: ").split(",")))
                    if tasks and all(t in ("observation", "forecast", "management", "scenario") for t in tasks):
                        timing_key = f"{profile}|{','.join(tasks)}" if profile else None
                        job.expected_seconds = self.timings.bounds(timing_key) if timing_key else None
                    message = "요청에 필요한 자료를 준비하는 중…"
                stamp = now()
                if job.progress != message:
                    job.stage_started_at = stamp
                job.progress = message
                job.last_activity_at = stamp

            try:
                progress("엔진 요청을 준비하는 중…")
                if self.timing_profile:
                    try:
                        profile = self.timing_profile()
                        if profile:
                            job.model_cold_at_start = profile.rsplit("/", 1)[-1] == "cold"
                    except (OSError, ValueError, TypeError):
                        pass  # 성능 측정 실패는 질문 처리를 막지 않는다.
                if self.before_ask:
                    self.before_ask(progress, deadline)
                if deadline is None:
                    reply = self.engine.ask(s.id, job.message, progress)
                else:
                    if time.monotonic() >= deadline:
                        raise EngineError("llm_timeout", "모델 준비 중 질문의 전체 제한 시간을 초과했습니다.")
                    # 배포 런타임은 전체 시한을 지원하는 V4 엔진에서만 이 설정을 켠다.
                    reply = cast(DeadlineEngine, self.engine).ask_with_deadline(s.id, job.message, progress, deadline)
            except EngineError as exc:
                job.status = "failed"
                job.error = {
                    "kind": exc.kind,
                    "message": ERROR_TEXT.get(exc.kind, ERROR_TEXT["engine_error"]),
                    "detail": exc.message,
                }
            except Exception as exc:  # noqa: BLE001 - 성공처럼 보이지 않게 실패로 기록한다.
                job.status = "failed"
                job.error = {"kind": "engine_error", "message": ERROR_TEXT["engine_error"], "detail": str(exc)}
            else:
                rid = new_id("res")
                self.responses[rid] = {"session_id": s.id, "job_id": job.id, "created_at": now(), "reply": reply}
                job.response_id = rid
                job.status = "completed"
                # 모델이 답변을 써서 화면에 나온 질문만 기록한다. 근거만 보인 빠른 종료(모델 장애 등)는 뺀다.
                if timing_key and reply.get("generation_status") in TIMED_GENERATION:
                    self.timings.record(timing_key, time.monotonic() - started)
            job.finished_at = now()

    # --- 공개 형태 ---------------------------------------------------------------
    def public_response(self, response_id: str) -> dict[str, Any]:
        stored = self.responses[response_id]
        r: EngineReply = stored["reply"]
        return {
            "session_id": stored["session_id"],
            "response_id": response_id,
            "engine_request_id": r["engine_request_id"],
            "intent": r["intent"],
            "result_status": result_status(r),
            "generation_status": r.get("generation_status"),
            "generation_reason": r.get("generation_reason"),
            "message": r["text"],
            "screen_text": r["screen_text"],
            "sections": r["sections"],
            "task_status": r["task_status"],
            "clarification_questions": r["clarification_questions"],
            "reference_request_id": r["reference_request_id"],
            "chart": r.get("chart"),
            "context": r.get("context"),
            "validation_passed": bool(r["validation"].get("passed")),
            "evidence_available": r.get(
                "evidence_available", r["sections"] is not None or bool(r["reference_request_id"])
            ),
            "created_at": stored["created_at"],
        }

    def public_job(self, job: Job) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "job_id": job.id,
            "session_id": job.session_id,
            "client_message_id": job.client_message_id,
            "job_status": job.status,
            "progress": job.progress,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "stage_started_at": job.stage_started_at,
            "last_activity_at": job.last_activity_at,
            "expected_seconds": job.expected_seconds,
            "model_cold_at_start": job.model_cold_at_start,
            "error": job.error,
            "response": self.public_response(job.response_id) if job.response_id else None,
        }

    def evidence(self, response_id: str) -> dict[str, Any] | None:
        stored = self.responses.get(response_id)
        if not stored:
            return None
        return {"response_id": response_id, "evidence_text": stored["reply"]["evidence_text"]}
