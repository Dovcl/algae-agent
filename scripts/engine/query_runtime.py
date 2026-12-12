"""Per-question deadlines, transport failures and progress in the deployment worker."""
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from http.client import HTTPException
import math
import os
import signal
import threading
import time
from urllib.error import HTTPError

import config


class ModelTimeout(TimeoutError):
    kind = "llm_timeout"


class AnswerTimeReserved(Exception):
    """The optional controller call reached its earlier deadline."""


class ModelUnavailable(OSError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


@dataclass
class RequestState:
    deadline: float
    progress: Callable[[str], None]
    selection_deadline: float | None = None
    last_stage: str = ""
    failure: OSError | None = None
    calls: list = field(default_factory=list)


_state = ContextVar("algent_request", default=None)


def web_interface():
    return os.environ.get("ALGENT_INTERFACE") == "web"


def cpu_web_interface():
    return web_interface() and os.environ.get("ACCELERATOR", "cpu") == "cpu"


@contextmanager
def question(progress, deadline=None):
    now = time.monotonic()
    end = now + config.QUERY_TIMEOUT_SECONDS
    if deadline is not None:
        # The API and the worker share the host's monotonic clock. Time spent
        # waiting for startup/model preparation therefore comes out of this budget.
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
            raise ValueError("질문 종료 시각이 올바르지 않습니다.")
        end = min(end, deadline)
    if end <= now:
        raise ModelTimeout("질문 처리 시간 한도를 초과했습니다.")
    token = _state.set(RequestState(end, progress))
    try:
        yield
    finally:
        _state.reset(token)


def controller_budget():
    state = _state.get()
    if state is None or not cpu_web_interface():
        return None
    # Both the writer and semantic reviewer make a model call. Keep time for
    # both while allowing the controller at least 40% of a fresh question.
    reserve = min(2 * config.LLM_CALL_TIMEOUT_SECONDS, 0.6 * config.QUERY_TIMEOUT_SECONDS)
    return state.deadline - reserve, reserve


@contextmanager
def decision_window(cutoff):
    state = _state.get()
    if cutoff is None or state is None:
        yield
        return
    previous = state.selection_deadline
    state.selection_deadline = cutoff
    try:
        yield
    finally:
        state.selection_deadline = previous


def budgeted_pipeline(operation):
    """A direct pipeline caller gets the same budget as the chat interface."""
    @wraps(operation)
    def run(*args, **kwargs):
        if _state.get() is not None:
            return operation(*args, **kwargs)
        with question(lambda _: None):
            return operation(*args, **kwargs)
    return run


def stage(message):
    state = _state.get()
    if state is not None:
        state.last_stage = message
        state.progress(message)


def remaining(limit):
    state = _state.get()
    if state is None:
        return limit
    seconds = min(limit, state.deadline - time.monotonic())
    if seconds <= 0:
        raise ModelTimeout("질문 처리 시간 한도를 초과했습니다.")
    return seconds


def failure():
    state = _state.get()
    if state is not None:
        if state.failure:
            return state.failure
        if time.monotonic() >= state.deadline:
            return ModelTimeout("질문 처리 시간 한도를 초과했습니다.")
    return None


def profile():
    state = _state.get()
    if state is None:
        return None
    return {"num_ctx": config.LLM_OPTIONS["num_ctx"], "calls": state.calls}


def classify(exc):
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return ModelTimeout("모델 응답 시간 한도를 초과했습니다.")
    detail = str(exc)
    if isinstance(exc, HTTPError):
        try:
            with absolute_io_timeout(1):
                detail += " " + exc.read(2048).decode("utf-8", "replace")
        except (OSError, HTTPException):
            pass
        finally:
            exc.close()
    if any(word in detail.lower() for word in (
        "out of memory", "requires more system memory", "requires more gpu memory",
        "failed to allocate", "cannot allocate memory", "insufficient memory"
    )):
        return ModelUnavailable("model_memory", "모델을 실행할 메모리가 부족합니다.")
    return ModelUnavailable("llm_unavailable", "모델 서버와의 연결이 끊겼습니다.")


@contextmanager
def absolute_io_timeout(seconds):
    # A socket timeout is an inactivity limit. A trickle of bytes must not keep
    # the single-threaded Linux worker blocked beyond this call's deadline.
    use_timer = (hasattr(signal, "setitimer") and
                 threading.current_thread() is threading.main_thread() and
                 signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0))
    if not use_timer:
        yield
        return

    def expired(signum, frame):
        raise ModelTimeout("모델 응답 시간 한도를 초과했습니다.")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@contextmanager
def model_call(operation, limit):
    """Trip the question's circuit on transport failure; a new question starts fresh."""
    state = _state.get()
    blocked = failure()
    if blocked:
        raise blocked
    seconds = remaining(limit)
    started = time.monotonic()
    limited_by_reserve = False
    if state is not None and state.selection_deadline is not None:
        window = state.selection_deadline - started
        if window <= 0:
            raise AnswerTimeReserved()
        if window < seconds:
            seconds = window
            limited_by_reserve = True
    metrics = {"operation": operation}
    if state is not None:
        metrics["stage"] = state.last_stage
    try:
        with absolute_io_timeout(seconds):
            yield seconds, metrics
    except (OSError, HTTPException) as exc:
        error = classify(exc)
        if limited_by_reserve and isinstance(error, ModelTimeout) and time.monotonic() >= state.selection_deadline:
            metrics["error"] = "answer_time_reserved"
            raise AnswerTimeReserved() from exc
        metrics["error"] = error.kind
        if state is not None:
            state.failure = error
        raise error from exc
    finally:
        metrics["seconds"] = round(time.monotonic() - started, 3)
        if state is not None:
            state.calls.append(metrics)


TOOL_STAGES = {
    "observation_query": "관측 자료를 조회하고 있습니다",
    "observation_read": "관측 자료를 조회하고 있습니다",
    "observation_history": "관측 이력을 조회하고 있습니다",
    "observation_analyze": "조회한 관측값을 계산하고 있습니다",
    "forecast_query": "농도 예측을 실행하고 있습니다",
    "forecast_prepare": "예측 모델 입력을 준비하고 있습니다",
    "forecast_base": "농도 예측을 실행하고 있습니다",
    "forecast_scenario": "조건을 반영한 예측을 실행하고 있습니다",
    "scenario_query": "조건을 반영한 예측을 실행하고 있습니다",
    "document_search": "관리 문서에서 근거를 찾고 있습니다",
    "rule_evaluate": "해당 지점의 관리 기준을 대조하고 있습니다",
}
