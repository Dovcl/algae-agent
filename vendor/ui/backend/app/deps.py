"""엔진과 서비스 객체를 앱 전체에서 하나만 만든다."""

from functools import lru_cache

from app.config import settings
from app.engine.base import Engine
from app.service import Service


def make_engine() -> Engine:
    if settings.engine == "c4":
        from app.engine.c4 import C4Engine

        return C4Engine(settings.c4_python_path, settings.c4_model_path)
    from app.engine.mock import MockEngine

    return MockEngine(delay=settings.mock_delay)


@lru_cache
def get_service() -> Service:
    return Service(make_engine(), workers=settings.workers)
