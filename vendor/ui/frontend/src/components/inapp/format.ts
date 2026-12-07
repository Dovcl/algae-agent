// 인앱 모드 표시용 작은 함수들. 엔진 값은 바꾸지 않고, 시각·지점 약칭·미리보기 글자만 만든다.
import type { EngineResponse, Site } from '../../api'
import type { Chat, Turn } from '../../chat'

const WEEK = ['일', '월', '화', '수', '목', '금', '토']
const pad = (n: number) => String(n).padStart(2, '0')

/** 14:32 */
export function clock(t: number) {
  const d = new Date(t)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export const dayKey = (t: number) => new Date(t).toDateString()

/** 날짜 칩: 11월 18일 (수) */
export function dayLabel(t: number) {
  const d = new Date(t)
  return `${d.getMonth() + 1}월 ${d.getDate()}일 (${WEEK[d.getDay()]})`
}

/** 목록 시각: 오늘은 14:32, 어제, 이번 주는 요일, 그 전은 11. 14 */
export function listTime(t: number, now = Date.now()) {
  const day = (x: number) => {
    const d = new Date(x)
    return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000
  }
  const diff = day(now) - day(t)
  if (diff <= 0) return clock(t)
  if (diff === 1) return '어제'
  const d = new Date(t)
  if (diff < 7) return WEEK[d.getDay()]
  return `${d.getMonth() + 1}. ${d.getDate()}`
}

/** 말풍선 시각: 내 질문은 보낸 시각, 봇 답은 서버가 응답을 만든 시각. 없으면 null. */
export function turnTime(t: Turn): number | null {
  if (t.role === 'user') return t.at ?? null
  if (t.state !== 'done' || !t.response) return null
  const v = Date.parse(t.response.created_at)
  return Number.isNaN(v) ? null : v
}

function lastResponse(chat: Chat): EngineResponse | null {
  for (let i = chat.turns.length - 1; i >= 0; i--) {
    const t = chat.turns[i]
    if (t.role === 'bot' && t.state === 'done' && t.response) return t.response
  }
  return null
}

/** 목록 아바타 색: 질문 종류(조회·예측·조치·시나리오) */
export type Kind = 'obs' | 'fc' | 'mg' | 'sc'
const KIND: Record<string, Kind> = { forecast: 'fc', scenario: 'sc', management: 'mg' }

export function kindOf(chat: Chat): Kind {
  const r = lastResponse(chat)
  return (r && KIND[r.intent]) || 'obs'
}

/**
 * 목록 아바타의 지점 두 글자. 응답의 지점 코드를 지원 지점 목록의 별칭(칠서, 해평 …)으로 바꾼다.
 * 응답에 지점이 없으면 제목에 들어 있는 지점 이름을 찾는다. 못 찾으면 null.
 */
export function siteLabel(chat: Chat, sites: Site[] | null): string | null {
  const r = lastResponse(chat)
  const code = r?.context?.site ?? r?.chart?.site
  const short = (s: Site) => (s.aliases[0] ?? s.name).slice(0, 2)
  if (code && sites) {
    const s = sites.find((x) => x.code === code)
    if (s) return short(s)
  }
  if (sites) {
    const s = sites.find((x) => [x.name, ...x.aliases].some((n) => chat.title.includes(n)))
    if (s) return short(s)
  }
  const name = r?.context?.site_name ?? r?.chart?.site_name
  return name ? name.split(' ').pop()!.slice(0, 2) : null
}

/** 목록의 마지막 답 미리보기. 표 줄·굵게 표시·근거 ID는 빼고 첫 줄만 보인다. */
export function preview(chat: Chat): string {
  const last = chat.turns[chat.turns.length - 1]
  if (!last) return ''
  if (last.role === 'user') return last.text
  if (last.state === 'pending') return '답변을 만드는 중…'
  if (last.state === 'failed') return '처리하지 못했어요. 다시 시도해 주세요.'
  const r = last.response
  if (!r) return ''
  const text = r.sections?.answer.join('\n') ?? r.message
  const line = text
    .split('\n')
    .map((l) => l.trim())
    .find((l) => l && !l.startsWith('|'))
  return (line ?? '')
    .replace(/\*\*/g, '')
    .replace(/\s*\[[A-Z]\d+\]/g, '')
    .trim()
}
