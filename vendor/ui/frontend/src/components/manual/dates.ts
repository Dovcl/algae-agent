import { DATES, type ManualSite } from './data'

// 날짜는 모두 'YYYY-MM-DD' 문자열로 다룬다. 계산은 UTC로 해서 시간대에 따라 하루가 밀리지 않게 한다.
const DAY = 86_400_000

export const addDays = (iso: string, n: number) => new Date(Date.parse(iso) + n * DAY).toISOString().slice(0, 10)
export const isMonday = (iso: string) => new Date(iso).getUTCDay() === 1
export const monthOf = (iso: string) => iso.slice(0, 7)

export function shiftMonth(month: string, n: number) {
  const [y, m] = month.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1 + n, 1)).toISOString().slice(0, 7)
}

/** 일요일부터 시작하는 달력 칸. 앞쪽 빈칸은 null. */
export function monthCells(month: string): (string | null)[] {
  const first = `${month}-01`
  const lead = new Date(first).getUTCDay()
  const count = Math.round((Date.parse(`${shiftMonth(month, 1)}-01`) - Date.parse(first)) / DAY)
  return [...Array<null>(lead).fill(null), ...Array.from({ length: count }, (_, i) => addDays(first, i))]
}

export function korean(iso: string) {
  const [y, m, d] = iso.split('-').map(Number)
  return `${y}년 ${m}월 ${d}일`
}

export const canLookup = (s: ManualSite, iso: string) =>
  isMonday(iso) && iso >= s.firstDate && iso <= DATES.observation.last

/** 예측 기준일로 쓸 수 있는 날인지. 아니면 달력에서 조회일로 표시한다. */
export const isBaseDate = (s: ManualSite, iso: string) =>
  s.forecast && isMonday(iso) && iso >= DATES.base.first && iso <= DATES.base.last
