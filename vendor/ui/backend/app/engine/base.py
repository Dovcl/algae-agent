"""엔진 어댑터가 지켜야 할 계약.

엔진 한 번의 응답(`EngineReply`)은 `Assistant.ask()`의 Response에서
화면에 필요한 필드만 고른 것이다. 값을 다시 계산하거나 문구를 바꾸지 않는다.
"""

from collections.abc import Callable
from typing import Any, NotRequired, Protocol, TypedDict

Progress = Callable[[str], None]


class EngineReply(TypedDict):
    intent: str  # control / clarify / out_of_scope / unsupported / observation ...
    text: str  # response.text
    screen_text: str  # response.screen_text (검증된 표시용 문자열)
    sections: dict[str, list[str]] | None  # presentation.sections
    validation: dict[str, Any]  # presentation.validation
    record_status: str | None  # record.status: answered / partial / unavailable
    task_status: dict[str, str] | None
    final_validation_passed: bool | None
    generation_status: NotRequired[str | None]
    generation_reason: NotRequired[str | None]
    evidence_available: NotRequired[bool]
    engine_request_id: str | None
    clarification_questions: list[str]
    reference_request_id: str | None
    evidence_text: str  # ask() 직후의 evidence_text() 스냅샷
    # 그래프용 값 (record.evidence에서 고른 관측·예측 q0.5). 그래프가 없는 답변은 None.
    chart: dict[str, Any] | None
    # 다음 질문이 이어받는 지점·기준일 (bot.site, bot.asof). 없으면 None.
    context: dict[str, Any] | None


class EngineError(Exception):
    """엔진 호출 실패. kind로 화면 안내를 고른다."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # llm_unavailable / engine_error / worker_down
        self.message = message


class Engine(Protocol):
    name: str

    def open(self, session_id: str) -> None: ...

    def ask(self, session_id: str, message: str, progress: Progress) -> EngineReply: ...

    def close(self, session_id: str) -> None: ...

    def sites(self) -> list[dict[str, Any]]: ...


class DeadlineEngine(Engine, Protocol):
    def ask_with_deadline(self, session_id: str, message: str, progress: Progress, deadline: float) -> EngineReply: ...
