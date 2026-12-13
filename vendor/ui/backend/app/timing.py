"""모델이 답변을 쓴 질문의 실행 시간을 보관해 같은 장치·작업의 소요 범위를 추정한다."""

import json
import math
import os
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

MIN_SAMPLES = 3  # 같은 장치·작업 조합에서 이만큼 쌓이면 범위를 보인다.


class TimingHistory:
    def __init__(self, directory: str | None):
        self.path = Path(directory, ".question-durations-v1.json") if directory else None
        self.lock = threading.Lock()
        self.samples: dict[str, list[float]] = {}
        if self.path:
            try:
                data = json.loads(self.path.read_bytes())
                for key, values in list(data.items())[-64:]:
                    if isinstance(values, list):
                        self.samples[key] = [
                            float(v) for v in values[-32:] if type(v) in (int, float) and 0 < v < 86400
                        ]
            except (OSError, ValueError, AttributeError):
                pass

    def record(self, key: str, seconds: float) -> None:
        with self.lock:
            self.samples[key] = (self.samples.pop(key, []) + [round(seconds, 2)])[-32:]
            if len(self.samples) > 64:
                del self.samples[next(iter(self.samples))]
            if self.path:
                temp = None
                try:
                    with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as f:
                        temp = Path(f.name)
                        json.dump(self.samples, f)
                    os.replace(temp, self.path)
                except OSError:
                    if temp:
                        with suppress(OSError):
                            temp.unlink(missing_ok=True)

    def bounds(self, key: str) -> tuple[int, int] | None:
        with self.lock:
            values = sorted(self.samples.get(key, []))
        if len(values) < MIN_SAMPLES:
            return None
        end = len(values) - 1
        return math.floor(values[math.floor(end * 0.1)]), math.ceil(values[math.ceil(end * 0.9)])
