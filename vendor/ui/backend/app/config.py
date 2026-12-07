"""환경 변수로 엔진 종류와 실제 엔진 위치를 정한다."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    # mock: 맥에서 화면 개발용 가짜 엔진, c4: 연구 서버의 MODEL_C4_V2
    engine: str = os.environ.get("ENGINE", "mock")
    # 실제 엔진 폴더와 그 엔진의 Python (엔진 의존성은 이 앱의 venv와 섞지 않는다).
    # 서버마다 달라 기본값을 두지 않는다. run_app.sh가 저장소 루트 .env에서 읽어 넘긴다.
    c4_model_dir: str = os.environ.get("C4_MODEL_DIR", "")
    c4_python: str = os.environ.get("C4_PYTHON", "")
    # mock 응답 지연(초). 화면의 처리 중 표시를 확인하려고 둔다.
    mock_delay: float = float(os.environ.get("MOCK_DELAY", "0.6"))
    # 동시에 처리할 대화 수. 같은 대화 안에서는 항상 순차 실행한다.
    workers: int = int(os.environ.get("WORKERS", "4"))

    def __post_init__(self) -> None:
        if self.engine == "c4" and not self.c4_model_dir:
            raise RuntimeError("ENGINE=c4에는 C4_MODEL_DIR(엔진 폴더 경로)이 필요합니다. .env.example 참고")

    @property
    def c4_model_path(self) -> Path:
        return Path(self.c4_model_dir)

    @property
    def c4_python_path(self) -> str:
        return self.c4_python or str(self.c4_model_path / ".venv" / "bin" / "python")


settings = Settings()
