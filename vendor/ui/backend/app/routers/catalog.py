from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_service
from app.engine.base import EngineError
from app.service import Service

router = APIRouter(tags=["catalog"])


@router.get("/catalog/sites")
def sites(service: Annotated[Service, Depends(get_service)]) -> dict[str, Any]:
    try:
        return {"sites": service.engine.sites()}
    except EngineError as exc:
        raise HTTPException(503, exc.message) from exc
