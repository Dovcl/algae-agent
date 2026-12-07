"""앱 서버 쪽에서 c4_worker 프로세스와 주고받는 어댑터."""

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

from app.engine.base import EngineError, EngineReply, Progress

WORKER = Path(__file__).with_name("c4_worker.py")


class C4Engine:
    name = "c4"

    def __init__(self, python: str, model_dir: Path):
        self.python = python
        self.model_dir = model_dir
        self.proc: subprocess.Popen[str] | None = None
        # 엔진 프로세스는 하나이고 요청은 한 번에 하나씩 보낸다 (GPU·LLM 자원 공유).
        self.lock = threading.Lock()
        self.next_id = 0
        self._sites: list[dict[str, Any]] | None = None

    def _start(self) -> None:
        if not Path(self.python).exists():
            raise EngineError("worker_down", f"엔진 Python을 찾을 수 없습니다: {self.python}")
        self.proc = subprocess.Popen(
            [self.python, "-B", str(WORKER), str(self.model_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        ready = self._read()
        if not ready.get("ok"):
            self.proc.terminate()
            self.proc = None
            raise EngineError("llm_unavailable", ready.get("error") or "엔진 준비 실패")

    def _read(self) -> dict[str, Any]:
        assert self.proc and self.proc.stdout
        line = self.proc.stdout.readline()
        if not line:
            self.proc = None
            raise EngineError("worker_down", "엔진 작업자가 종료되었습니다.")
        return json.loads(line)

    def _call(self, op: str, progress: Progress | None = None, **fields: Any) -> dict[str, Any]:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            assert self.proc and self.proc.stdin
            self.next_id += 1
            rid = self.next_id
            self.proc.stdin.write(json.dumps({"id": rid, "op": op, **fields}, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            while True:
                msg = self._read()
                if msg.get("id") != rid:
                    continue
                if msg["type"] == "progress":
                    if progress:
                        progress(msg["message"])
                    continue
                if not msg.get("ok"):
                    raise EngineError(msg.get("kind", "engine_error"), msg.get("error", ""))
                return msg["data"]

    def open(self, session_id: str) -> None:
        self._call("open", session=session_id)

    def ask(self, session_id: str, message: str, progress: Progress) -> EngineReply:
        return self._call("ask", progress, session=session_id, message=message)  # type: ignore[return-value]

    def close(self, session_id: str) -> None:
        try:
            self._call("close", session=session_id)
        except EngineError:
            pass  # 작업자가 이미 내려가 있으면 지울 상태도 없다.

    def sites(self) -> list[dict[str, Any]]:
        if self._sites is None:
            self._sites = self._call("sites")["sites"]
        return self._sites
