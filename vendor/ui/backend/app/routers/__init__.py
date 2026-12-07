from fastapi import APIRouter

from app.routers import catalog, chat, health

# /api 접두사는 여기서 한 번만 붙인다.
api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(chat.router)
api_router.include_router(catalog.router)
