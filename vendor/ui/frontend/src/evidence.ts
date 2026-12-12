/*
 * 상세 근거 문자열을 화면 조각으로 나누는 순수 함수. 글자는 바꾸지 않고 그리는 방식만 정한다.
 * - "[제목]" 줄로 묶음을 나눈다.
 * - 묶음 안의 마크다운 표 → 표 (엔진 열 그대로)
 * - "2023-06-05 · WT_CS: 24.3" 같은 모델 입력 줄이 이어지면 → 입력 열 × 날짜 표
 * - 안쪽 "[적용 조건]" 같은 줄 → 소제목
 * - 나머지 → 문장 (고정폭 상자, **굵게**·[F1] 칩은 RichText가 처리)
 */
import { EMPTY, splitBlocks, type Table } from './table'

export type Block = { title: string; body: string }
export type Part =
  | { kind: 'text'; text: string }
  | { kind: 'heading'; text: string }
  | { kind: 'table'; table: Table }

/**
 * 엔진 근거 문자열을 "[제목]" 줄 기준으로 나눈다. 내용은 바꾸지 않는다.
 * "[전체 검증 답변]" 안에도 [답변] 같은 제목이 있으므로, 그 뒤로는 [인용 출처]만 새 묶음으로 본다.
 */
export function splitEvidence(text: string): Block[] {
  const clean = text.replace(/^─+$/gm, '').trim()
  const blocks: Block[] = []
  let inFull = false
  for (const chunk of clean.split(/\n{2,}/)) {
    const lines = chunk.split('\n')
    const head = lines[0].match(/^\[([^\]]+)\]$/)
    if (head && (!inFull || head[1] === '인용 출처')) {
      inFull = head[1] === '전체 검증 답변' || head[1] === '전체 답변'
      blocks.push({ title: head[1], body: lines.slice(1).join('\n') })
    } else if (blocks.length) {
      const last = blocks[blocks.length - 1]
      last.body = last.body ? `${last.body}\n\n${chunk}` : chunk
    } else {
      blocks.push({ title: '', body: chunk })
    }
  }
  return blocks
}

const INPUT = /^(\d{4}-\d{2}-\d{2}) · ([^:]+): (.+)$/
const HEADING = /^\[([^\]]+)\]$/
const CITE = /^\[[A-Z]\d+\]$/

/** 이어진 모델 입력 줄을 "입력 열 × 날짜" 표로 바꾼다. 같은 칸이 두 번 나오면 표로 만들지 않는다. */
function inputTable(lines: string[]): Table | null {
  const dates: string[] = []
  const keys: string[] = []
  const cell = new Map<string, string>()
  for (const line of lines) {
    const [, date, key, value] = line.match(INPUT)!
    if (cell.has(`${key}|${date}`)) return null
    cell.set(`${key}|${date}`, value)
    if (!dates.includes(date)) dates.push(date)
    if (!keys.includes(key)) keys.push(key)
  }
  return {
    caption: null,
    header: ['입력', ...dates],
    align: ['left', ...dates.map(() => 'right' as const)],
    rows: keys.map((k) => [k, ...dates.map((d) => cell.get(`${k}|${d}`) ?? EMPTY)]),
  }
}

/** 한 묶음의 본문을 화면 조각으로 나눈다. */
export function evidenceParts(body: string): Part[] {
  const parts: Part[] = []
  for (const b of splitBlocks(body)) {
    if (b.kind === 'table') {
      parts.push(b)
      continue
    }
    const lines = b.text.split('\n')
    let text: string[] = []
    const flush = () => {
      // 앞뒤 빈 줄만 걷어 낸다 (문장 사이 빈 줄은 그대로)
      const t = text.join('\n').replace(/^\n+|\n+$/g, '')
      if (t) parts.push({ kind: 'text', text: t })
      text = []
    }
    for (let i = 0; i < lines.length; ) {
      const line = lines[i]
      if (INPUT.test(line)) {
        let j = i
        while (j < lines.length && INPUT.test(lines[j])) j++
        const table = j - i >= 2 ? inputTable(lines.slice(i, j)) : null
        if (table) {
          flush()
          parts.push({ kind: 'table', table })
          i = j
          continue
        }
      }
      const head = line.match(HEADING)
      if (head && !CITE.test(line)) {
        flush()
        parts.push({ kind: 'heading', text: head[1] })
      } else {
        text.push(line)
      }
      i++
    }
    flush()
  }
  return parts
}
