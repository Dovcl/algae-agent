import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routers import api_router

app = FastAPI(title="조류 관리 RAG-LLM 앱")
app.include_router(api_router)

# 연구 서버에서는 빌드한 화면(frontend/dist)을 같은 포트로 함께 내보낸다.
# 개발 중(맥)에는 Vite 개발 서버가 화면을 맡으므로 이 변수를 두지 않는다.
_dist = os.environ.get("FRONTEND_DIST")
if _dist and Path(_dist).is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
