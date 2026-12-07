import { Fragment, type ReactNode } from 'react'

// 엔진 문자열을 HTML로 해석하지 않는다. 줄바꿈은 CSS(pre-wrap)로 보존하고,
// **굵게**와 근거 ID([F1], [D2] 등)만 표시용으로 바꾼다.
const TOKEN = /(\*\*[^*]+\*\*|\[(?:D|F|C|R|U|H|O|A)\d+\])/g

export function RichText({ text }: { text: string }) {
  const parts = text.split(TOKEN)
  const out: ReactNode[] = parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**')) return <strong key={i}>{part.slice(2, -2)}</strong>
    const cite = part.match(/^\[([A-Z]\d+)\]$/)
    if (cite) {
      return (
        <span key={i} className="cite" title={citeTitle(cite[1])}>
          {cite[1]}
        </span>
      )
    }
    return <Fragment key={i}>{part}</Fragment>
  })
  return <span className="rich">{out}</span>
}

function citeTitle(id: string) {
  const kind: Record<string, string> = {
    O: '관측값',
    F: 'TFT 예측',
    C: '계산',
    D: '관리문서',
    R: '매뉴얼 규칙',
    U: '사용자 가정값',
    A: '분석',
    H: '이력',
  }
  return `근거 ${id} · ${kind[id[0]] ?? '근거'}`
}
