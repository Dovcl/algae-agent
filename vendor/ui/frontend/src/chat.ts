// 화면에 쌓이는 대화 기록. 엔진 대화 상태는 서버 메모리에만 있으므로,
// 여기서 저장하는 것은 "화면 기록"뿐이다. 지난 대화를 다시 열면 새 엔진 세션으로 이어진다.
import type { EngineResponse } from './api'

export type BotTurn = {
  id: string
  role: 'bot'
  question: string
  state: 'pending' | 'done' | 'failed'
  progress?: string | null
  submittedAt?: number
  stageStartedAt?: string | null
  startedAt?: string | null
  expectedSeconds?: [number, number] | null
  modelColdAtStart?: boolean | null
  jobId?: string
  response?: EngineResponse
  error?: string
}
// at: 보낸 시각(ms). 인앱 모드 말풍선에만 쓰고, 이 필드가 생기기 전에 저장한 기록에는 없다.
export type UserTurn = { id: string; role: 'user'; text: string; at?: number }
export type Turn = UserTurn | BotTurn

export type Chat = {
  id: string
  title: string
  updatedAt: number
  turns: Turn[]
}

const KEY = 'algae-agent.chats.v1'
const MAX_CHATS = 30

export const uid = () => crypto.randomUUID()

export function loadChats(): Chat[] {
  try {
    const raw = localStorage.getItem(KEY)
    const list = raw ? (JSON.parse(raw) as Chat[]) : []
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

export function saveChats(chats: Chat[]) {
  // 처리 중인 턴은 저장하지 않는다 (새로고침 뒤에 영원히 "처리 중"으로 남지 않게).
  const clean = chats.slice(0, MAX_CHATS).map((c) => ({
    ...c,
    turns: c.turns.filter((t) => t.role === 'user' || t.state !== 'pending'),
  }))
  try {
    localStorage.setItem(KEY, JSON.stringify(clean))
  } catch {
    /* 저장 공간이 없거나 막혀 있으면 기록 없이 동작한다 */
  }
}

export function newChat(question: string, turns: Turn[]): Chat {
  return { id: uid(), title: titleOf(question), updatedAt: Date.now(), turns }
}

/** 첫 질문으로 짧은 제목을 만든다. */
export function titleOf(question: string) {
  const q = question.replace(/\s+/g, ' ').trim()
  return q.length > 26 ? `${q.slice(0, 25)}…` : q
}
