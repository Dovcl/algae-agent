"""Load EXAONE once per app process, outside the browser startup path."""
import json
import os
import re
import threading
import time
import urllib.error
from datetime import datetime, timezone

from bootstrap import ollama_json
from diagnostics import GIB, collect_resources


def model_settings():
    return os.environ.get("LLM_MODEL", "exaone3.5:7.8b"), int(os.environ.get("ALGENT_NUM_CTX", "32768"))


def unload_immediately():
    duration = os.environ.get("OLLAMA_KEEP_ALIVE", "10m").strip()
    return re.fullmatch(r"(?:0+(?:\.0+)?(?:ns|us|µs|ms|s|m|h)?)+", duration) is not None


def configure_cpu_threads():
    """Ollama may count all host CPUs even when Docker only allows a few."""
    if os.environ.get("ACCELERATOR", "cpu") != "cpu":
        return
    configured = os.environ.get("ALGENT_CPU_THREADS", "auto")
    if configured != "auto":
        if not configured.isdecimal() or not 1 <= int(configured) <= 1024:
            raise ValueError("ALGENT_CPU_THREADS에는 auto 또는 1~1024의 정수를 입력하세요.")
        return
    cpu = collect_resources()["cpu"]
    effective, host = cpu["effective_cores"], cpu["logical_count"]
    if effective is not None and host and effective < host:
        os.environ["ALGENT_CPU_THREADS"] = str(max(1, int(effective)))


def loaded_model(*, timeout=3):
    model, _ = model_settings()
    models = ollama_json("/api/ps", timeout=timeout)["models"]
    return next((item for item in models if item.get("name") == model or item.get("model") == model), None)


def processor_of(item):
    total, vram = item.get("size"), item.get("size_vram")
    if not isinstance(total, int) or total <= 0 or not isinstance(vram, int) or vram < 0:
        return None
    if vram == 0:
        return "cpu"
    return "gpu" if vram >= total else "mixed"


def load_model(probe=False):
    model, context = model_settings()
    body = {"model": model, "stream": False, "options": {"num_ctx": context}}
    threads = os.environ.get("ALGENT_CPU_THREADS", "auto")
    if os.environ.get("ACCELERATOR", "cpu") == "cpu" and threads != "auto":
        body["options"]["num_thread"] = int(threads)
    if probe:
        body["prompt"] = "1"
        body["options"]["num_predict"] = 1
        if unload_immediately():
            body["keep_alive"] = "10s"
    timeout = int(os.environ.get("ALGENT_LLM_CALL_TIMEOUT_SECONDS", "180"))
    reply = ollama_json("/api/generate", payload=body, timeout=timeout)
    if not reply.get("done") or reply.get("error") or (probe and not reply.get("eval_count")):
        raise ValueError("모델의 로딩 또는 짧은 추론이 완료되지 않았습니다.")
    try:
        item = loaded_model()
    finally:
        if probe and unload_immediately():
            ollama_json("/api/generate", payload={"model": model, "stream": False, "keep_alive": 0}, timeout=timeout)
    if not item:
        raise ValueError("Ollama에서 메모리에 올라간 모델을 확인할 수 없습니다.")
    return item


class GpuUnavailable(RuntimeError):
    """The selected backend could not offload; an auto launcher can try CPU."""


def verify_gpu():
    try:
        item = load_model(probe=True)
    except urllib.error.HTTPError as exc:
        report = exc.read(8192).decode(errors="replace").lower()
        if any(term in report for term in ("out of memory", "requires more system memory", "requires more gpu memory",
                                           "cuda error", "cudamalloc", "failed to allocate", "no cuda-capable device")):
            raise GpuUnavailable("선택한 GPU에서 모델을 로드할 수 없습니다. VRAM과 드라이버를 확인해 주세요.") from exc
        raise
    processor = processor_of(item)
    if processor == "cpu":
        raise GpuUnavailable("모델이 CPU에서만 실행되었습니다.")
    if processor is None:
        raise ValueError("Ollama 응답에서 실제 GPU 메모리 사용량을 확인할 수 없습니다.")
    return processor


class ModelWarmup:
    def __init__(self):
        self.finished = threading.Event()
        self.finished.set()
        self.info = {"status": "disabled", "processor": None}

    def timing_profile(self):
        try:
            item = loaded_model(timeout=1)
            residency = processor_of(item) if item else "cold"
            if item and item.get("context_length") != model_settings()[1]:
                residency = "cold"
            if not residency:
                return None
            device = os.environ.get("ALGENT_GPU_NAME") or os.environ.get("NVIDIA_DEVICE_ID", "0")
            cores = len(os.sched_getaffinity(0))
            model, context = model_settings()
            return "/".join((model, str(cores), os.environ.get("ACCELERATOR", "cpu"), device, str(context), residency))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def start(self, pool):
        mode = os.environ.get("ALGENT_WARMUP", "auto")
        if mode not in {"0", "1", "auto"}:
            raise ValueError("ALGENT_WARMUP 값은 auto, 1, 0 중에서 선택하세요.")
        if mode == "0" or unload_immediately():
            return
        if mode == "auto" and os.environ.get("ACCELERATOR") != "nvidia":
            available = collect_resources()["memory"]["effective_available_bytes"]
            if available is None or available < 16 * GIB:
                self.info = {"status": "disabled", "processor": None, "detail": "첫 질문을 보낼 때 모델을 불러옵니다."}
                return
        self.info = {"status": "loading", "processor": None, "detail": "답변 모델을 불러오는 중입니다."}
        self.finished.clear()
        pool.submit(self._run)

    def _run(self):
        try:
            item = loaded_model()
            if not item or item.get("context_length") != model_settings()[1]:
                item = load_model()
            processor = processor_of(item)
            device = os.environ.get("ALGENT_GPU_NAME") or f"NVIDIA #{os.environ.get('NVIDIA_DEVICE_ID', '0')}"
            self.info = {"status": "ready", "processor": processor,
                         "device": device if processor in {"mixed", "gpu"} else None,
                         "checked_at": datetime.now(timezone.utc).isoformat()}
        except Exception as exc:
            print(json.dumps({"deployment": "model_warmup_failed", "error": str(exc)}, ensure_ascii=False), flush=True)
            self.info = {"status": "failed", "processor": None,
                         "detail": "모델을 미리 불러오지 못했습니다. 메모리와 Ollama 상태를 확인한 뒤 질문을 보내 다시 시도하세요."}
        finally:
            self.finished.set()

    def wait_for_first_question(self, progress, deadline=None):
        if not self.finished.is_set():
            progress("답변 모델을 불러오는 중…")
            remaining = max(0, deadline - time.monotonic()) if deadline is not None else None
            if not self.finished.wait(timeout=remaining):
                from app.engine.base import EngineError
                raise EngineError("llm_timeout", "모델을 불러오는 동안 질문 처리 시간 한도를 초과했습니다.")
