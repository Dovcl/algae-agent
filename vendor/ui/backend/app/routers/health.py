from typing import Annotated

from fastapi import APIRouter, Depends

from app.deps import get_service
from app.service import Service

router = APIRouter(tags=["health"])


@router.get("/health")
def health(service: Annotated[Service, Depends(get_service)]) -> dict[str, str]:
    return {"status": "ok", "engine": service.engine.name, "instance_id": service.instance_id}
