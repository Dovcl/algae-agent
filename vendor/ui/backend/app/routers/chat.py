"""인수인계서 9장의 HTTP 계약 제안을 그대로 구현한다."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.deps import get_service
from app.engine.base import EngineError
from app.service import Service

router = APIRouter(tags=["chat"])
ServiceDep = Annotated[Service, Depends(get_service)]


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    client_message_id: str = Field(min_length=1, max_length=100)


@router.post("/sessions", status_code=201)
def create_session(service: ServiceDep) -> dict[str, str]:
    try:
        s = service.create_session()
    except EngineError as exc:
        raise HTTPException(503, exc.message) from exc
    return {"session_id": s.id, "created_at": s.created_at}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, service: ServiceDep) -> Response:
    if not service.close_session(session_id):
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return Response(status_code=204)


@router.post("/sessions/{session_id}/messages", status_code=202)
def post_message(session_id: str, body: MessageIn, service: ServiceDep, response: Response) -> dict[str, Any]:
    s = service.get_session(session_id)
    if not s:
        raise HTTPException(404, "대화를 찾을 수 없습니다. 새 대화를 시작해 주세요.")
    message = body.message.strip()
    if not message:
        raise HTTPException(422, "질문을 입력해 주세요.")
    job, created = service.submit(s, message, body.client_message_id)
    if not created:
        response.status_code = 200  # 같은 요청의 재전송: 새로 실행하지 않음
    return {"job_id": job.id, "job_status": job.status}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, service: ServiceDep) -> dict[str, Any]:
    job = service.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "작업을 찾을 수 없습니다.")
    return service.public_job(job)


@router.get("/responses/{response_id}/evidence")
def get_evidence(response_id: str, service: ServiceDep) -> dict[str, Any]:
    ev = service.evidence(response_id)
    if not ev:
        raise HTTPException(404, "응답을 찾을 수 없습니다.")
    return ev
