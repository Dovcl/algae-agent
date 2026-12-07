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
