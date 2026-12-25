import manualJson from './assets/manual.json'
import sitesJson from './assets/sites.json'

// 매뉴얼 자료. 원본은 Figma 매뉴얼 전달 자료(sites.json, manual.json)이고 값은 바꾸지 않는다.
// /api/catalog/sites는 모델이 등록된 21곳만 주므로 지점 38곳은 여기서 읽는다.
export interface ManualSite {
  name: string
  code: string
  river: string
  region: string
  lon: number
  lat: number
  /** 두 지도 SVG(0 0 604 624)와 같은 좌표 */
  x: number
  y: number
  forecast: boolean
  /** 모델은 있지만 자료와 입력 항목이 달라 예측이 막힌 곳 */
  blocked: boolean
  firstDate: string
  lastCellDate: string
  managementType: string | null
}

export const SITES = sitesJson as ManualSite[]
export const QUESTIONS = manualJson.questions
export const VARIABLES = manualJson.variables
export const DATES = manualJson.dates

export const RIVERS = ['한강', '낙동강', '금강', '영산강'] as const
export type River = (typeof RIVERS)[number]
export type MapArea = '전국' | River
export type SiteFilter = 'all' | 'forecast' | 'lookup'

export const PAGES = ['질문', '답변', '지점', '날짜', '변수', '안내'] as const
export type Page = (typeof PAGES)[number]

export const MAP_CREDIT = '© OpenStreetMap 기여자(ODbL), Natural Earth'

export const inFilter = (s: ManualSite, f: SiteFilter) => f === 'all' || s.forecast === (f === 'forecast')

/** 모델이 등록되지 않은 17곳은 이름 대신 코드로 물어야 한다. */
export const needsCode = (s: ManualSite) => !s.forecast && !s.blocked
export const questionName = (s: ManualSite) => (needsCode(s) ? s.code : s.name)

export function forecastNote(s: ManualSite) {
  if (s.forecast) return '7일 후 세포수를 예측할 수 있습니다.'
  if (s.blocked) return '모델과 자료의 입력 항목이 달라 예측할 수 없습니다.'
  return '예측 모델이 없어 관측값만 볼 수 있습니다.'
}
