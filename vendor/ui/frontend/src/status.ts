import type { EngineResponse } from './api'

// 답변 상태 이름표. 기본 화면(Answer)과 인앱 모드(Bubbles)가 같이 쓴다.

// 정상 답변에는 상태 표시를 붙이지 않는다. 특이 상태만 보인다 (Figma StatusLabel).
export const STATUS: Record<string, { label: string; tone: string }> = {
  partial: { label: '일부만 처리', tone: 'warn' },
  unavailable: { label: '자료 없음', tone: 'danger' },
  clarify: { label: '추가 정보 필요', tone: 'ask' },
  out_of_scope: { label: '지원 범위 밖', tone: 'muted' },
  unsupported: { label: '지원하지 않는 요청', tone: 'muted' },
}

export const TASK: Record<string, string> = {
  observation: '조회',
  forecast: '예측',
  management: '관리',
  scenario: '시나리오',
}

const GENERATION: Record<string, { label: string; tone: string }> = {
  partial_response: { label: '확인 필요 · 부분 응답', tone: 'warn' },
  unverified: { label: '미검증 초안', tone: 'warn' },
  evidence_only: { label: '확보한 근거만 제공', tone: 'warn' },
  failed: { label: '답변 생성 실패', tone: 'danger' },
  binding_incomplete: { label: '일부 항목 확인 못함', tone: 'warn' },
}

/** 문장까지 근거와 대조를 마친 답변 (엔진 4.7부터 constrained_generation·reviewed_structured 추가) */
const REVIEWED = new Set(['generated', 'constrained_generation', 'reviewed_structured'])

/** 모델 문장 대신 도구 결과로 구성한 답변. 사유가 있으면 모델 작성·검토가 끝나지 못한 것이다. */
const direct = (r: EngineResponse) => r.generation_status === 'verified_structured' && !!r.generation_reason

export function retryableAnswer(r: EngineResponse) {
  return !!GENERATION[r.generation_status ?? ''] || direct(r)
}

export function answerStatus(r: EngineResponse) {
  if (r.generation_status === 'evidence_only' && !r.evidence_available) {
    return { label: '답변에 필요한 근거를 확보하지 못함', tone: 'warn' }
  }
  if (direct(r) && r.result_status === 'answered') {
    return { label: '조회·계산 결과로 구성한 답변', tone: 'warn' }
  }
  if (REVIEWED.has(r.generation_status ?? '') && r.result_status === 'answered') {
    return { label: '검증된 답변', tone: 'muted' }
  }
  return GENERATION[r.generation_status ?? ''] ?? STATUS[r.result_status]
}

export function generationReason(r: EngineResponse) {
  if (!retryableAnswer(r)) return undefined
  const reasons: Record<string, string> = {
    llm_timeout: '모델 응답 또는 검증 시간이 초과되었습니다.',
    llm_unavailable: '답변을 생성하는 동안 모델 서버와의 연결이 끊겼습니다.',
    model_memory: '모델을 실행할 메모리가 부족합니다. 실행 창의 메모리 안내를 확인해 주세요.',
  }
  return reasons[r.generation_reason ?? '']
}
