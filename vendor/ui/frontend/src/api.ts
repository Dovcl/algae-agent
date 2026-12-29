// 백엔드 계약(app-draft-1). 화면은 엔진 값을 다시 계산하지 않고 그대로 보여 준다.

export type ResultStatus =
  | 'answered'
  | 'partial'
  | 'unavailable'
  | 'clarify'
  | 'out_of_scope'
  | 'unsupported'
  | 'info'
  | (string & {})

export interface Sections {
  answer: string[]
  criteria: string[]
  notices: string[]
  sources: string[]
}

export interface EngineResponse {
  session_id: string
  response_id: string
  engine_request_id: string | null
  intent: string
  generation_status?: string | null
  generation_reason?: string | null
  result_status: ResultStatus
  message: string
  screen_text: string
  sections: Sections | null
  task_status: Record<string, string> | null
  clarification_questions: string[]
  reference_request_id: string | null
  validation_passed: boolean
  evidence_available: boolean
  created_at: string
  // 그래프·맥락 줄 이전에 브라우저에 저장된 응답에는 없다.
  chart?: Chart | null
  context?: EngineContext | null
}

/** 엔진 결과(record.evidence)에서 고른 그래프 값. 예측은 중앙값(q0.5)만 온다. */
export interface Chart {
  kind: 'forecast' | 'scenario' | 'observation' | 'guidance'
  site: string
  site_name: string
  site_category: string
  site_alert: boolean
  variable: string
  variable_name: string
  unit: string
  bands: { from: number; label: string }[] // 상수원 구간 조류경보 기준 (참고용 배경 띠)
  asof: string | null
  input_ref: string | null // 예측의 입력 관측이면 그 예측 ID (F1)
  observed: { date: string; value: number | null; ref: string | null; imputed: boolean }[] // value null = 결측
  forecasts: { date: string; value: number; ref: string | null; role: 'base' | 'changed' }[]
  condition: string | null // 조건 변경 문구 (엔진 describe_change)
  // 관리지침(guidance): 질문에서 제시한 연속 측정값과 엔진 규칙의 단계. 실측 조회값이 아니다.
  reported?: { values: number[]; band: string; table: string | null } | null
}

/** 다음 질문이 이어받는 지점·기준일 (엔진 bot.site, bot.asof). */
export interface EngineContext {
  site: string
  site_name: string
  asof: string | null
}

export interface Job {
  job_id: string
  session_id: string
  client_message_id: string
  started_at?: string | null
  stage_started_at?: string | null
  last_activity_at?: string | null
  expected_seconds?: [number, number] | null
  model_cold_at_start?: boolean | null
  job_status: 'queued' | 'running' | 'completed' | 'failed'
  progress: string | null
  error: { kind: string; message: string; detail?: string } | null
  response: EngineResponse | null
}

export interface Site {
  code: string
  name: string
  river: string
  kind: string
  aliases: string[]
  columns: string[]
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      /* 본문이 JSON이 아닐 수 있다 */
    }
    throw new ApiError(res.status, detail)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

export const api = {
  health: () => request<{ status: string; engine: string; instance_id?: string }>('/health', {
    cache: 'no-store', signal: AbortSignal.timeout(5000),
  }),
  warmup: () => request<Warmup>('/deployment/warmup', {
    cache: 'no-store', signal: AbortSignal.timeout(5000),
  }),
  createSession: () => request<{ session_id: string }>('/sessions', { method: 'POST' }),
  deleteSession: (id: string) => request<void>(`/sessions/${id}`, { method: 'DELETE' }),
  postMessage: (id: string, message: string, clientMessageId: string) =>
    request<{ job_id: string }>(`/sessions/${id}/messages`, {
      method: 'POST',
      body: JSON.stringify({ message, client_message_id: clientMessageId }),
    }),
  job: (id: string) => request<Job>(`/jobs/${id}`, { cache: 'no-store', signal: AbortSignal.timeout(10000) }),
  evidence: (responseId: string) =>
    request<{ response_id: string; evidence_text: string }>(`/responses/${responseId}/evidence`),
  sites: () => request<{ sites: Site[] }>('/catalog/sites'),
}

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** 작업이 끝날 때까지 상태를 조회한다. 진행 메시지는 onProgress로 넘긴다. */
export async function waitForJob(jobId: string, onProgress: (job: Job) => void): Promise<Job> {
  for (;;) {
    const job = await api.job(jobId)
    if (job.job_status === 'completed' || job.job_status === 'failed') return job
    onProgress(job)
    await sleep(500)
  }
}


export interface Warmup {
  status: 'disabled' | 'loading' | 'ready' | 'failed'
  detail?: string
  device?: string
  processor?: 'gpu' | 'cpu' | 'mixed' | null
}
