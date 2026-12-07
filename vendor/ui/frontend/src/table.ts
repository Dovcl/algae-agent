/*
 * 엔진 답변 안의 마크다운 표를 Figma DataTable(항목별·날짜별)로 바꿔 그리기 위한 순수 함수.
 * 칸 글자(숫자·단위·근거 ID)는 앞뒤 공백만 지우고 한 글자도 바꾸지 않는다. 배치만 바꾼다.
 * 모양이 예상과 조금이라도 다르면 엔진 표의 열을 그대로 쓰고, 표로 읽을 수 없으면 원문 문장으로 둔다.
 */

export type Align = 'left' | 'right' | 'center'

export interface Table {
  caption: string | null
  header: string[]
  align: Align[]
  rows: string[][]
}

export type Block = { kind: 'text'; text: string } | { kind: 'table'; table: Table }

const ROW = /^\|.*\|$/
const SEP = /^\|(\s*:?-{3,}:?\s*\|)+$/
// 관리문서 표는 마지막 행 뒤에 근거 ID가 붙어 온다: "| … | … | [D2]"
const TRAIL = /^(\|.*\|)\s*((?:\[[A-Z]\d+\]\s*)+)$/
// presentation.py가 관측 행이 2개 이상일 때 만드는 표의 머리줄
const ENGINE_ROWS = ['지점', '관측일', '항목', '관측값', '근거']
// 표에 없는 칸 (엔진이 표에서 뺀 결측 등)
export const EMPTY = '—'

function cells(line: string): string[] {
  // 엔진 관측 표는 칸 안에 |를 쓰지 않는다. 문서 표처럼 \| 로 이스케이프된 경우만 글자로 되돌리고,
  // 문서 표 칸 안의 <br>은 HTML로 해석하지 않고 줄바꿈으로만 바꾼다.
  return line
    .slice(1, -1)
    .split(/(?<!\\)\|/)
    .map((c) =>
      c
        .trim()
        .replace(/\\\|/g, '|')
        .replace(/\s*<br\s*\/?>\s*/gi, '\n'),
    )
}

function alignOf(sep: string): Align {
  if (sep.startsWith(':') && sep.endsWith(':')) return 'center'
  return sep.endsWith(':') ? 'right' : 'left'
}

const uniq = (xs: string[]) => [...new Set(xs)]

/** 한 답변 줄을 문장 덩어리와 표 덩어리로 나눈다. 표가 없으면 문장 덩어리 하나다. */
export function splitBlocks(text: string): Block[] {
  const lines = text.split('\n')
  const out: Block[] = []
  let buf: string[] = []
  const flush = () => {
    if (buf.length) out.push({ kind: 'text', text: buf.join('\n') })
    buf = []
  }
  for (let i = 0; i < lines.length; ) {
    const head = lines[i].trim()
    const sep = (lines[i + 1] ?? '').trim()
    if (ROW.test(head) && SEP.test(sep)) {
      const header = cells(head)
      const align = cells(sep).map(alignOf)
      const rows: string[][] = []
      let trail = ''
      let j = i + 2
      while (j < lines.length) {
        const line = lines[j].trim()
        const end = line.match(TRAIL)
        if (ROW.test(line)) rows.push(cells(line))
        else if (end) {
          rows.push(cells(end[1]))
          trail = end[2].trim()
        } else break
        j++
        if (trail) break
      }
      if (rows.length && align.length === header.length && rows.every((r) => r.length === header.length)) {
        flush()
        out.push({ kind: 'table', table: reshape({ caption: null, header, align, rows }) })
        if (trail) out.push({ kind: 'text', text: trail })
        i = j
        continue
      }
    }
    buf.push(lines[i])
    i++
  }
  flush()
  return out
}

type Obs = { date: string; item: string; value: string; unit: string; ref: string }

/**
 * 엔진 관측 표(지점·관측일·항목·관측값·근거)를 Figma 배치로 바꾼다.
 * - 한 날짜: 항목별 (항목 | 값 | 단위 | 근거)
 * - 여러 날짜: 날짜별 (관측일 | 항목 (단위) … | 근거). 최근 날짜가 아래 (엔진 순서 그대로)
 * - 모든 행이 같은 지점·날짜이면 그 값은 캡션으로 올린다.
 */
export function reshape(t: Table): Table {
  if (t.header.join('|') !== ENGINE_ROWS.join('|')) return t
  const sites = uniq(t.rows.map((r) => r[0]))
  if (sites.length !== 1) return t
  const obs: Obs[] = []
  for (const [, date, item, cell, ref] of t.rows) {
    // "1,871 cells/mL" → 값 "1,871", 단위 "cells/mL" (마지막 공백에서 나눈다)
    const m = cell.match(/^(.*\S)\s+(\S+)$/)
    if (!m) return t
    obs.push({ date, item, value: m[1], unit: m[2], ref })
  }
  const unitOf = new Map<string, string>()
  for (const o of obs) {
    if ((unitOf.get(o.item) ?? o.unit) !== o.unit) return t
    unitOf.set(o.item, o.unit)
  }
  if (new Set(obs.map((o) => `${o.date}|${o.item}`)).size !== obs.length) return t

  const dates = uniq(obs.map((o) => o.date))
  const items = uniq(obs.map((o) => o.item))
  if (dates.length === 1) {
    return {
      caption: `원본 관측값 · ${sites[0]} · ${dates[0]}`,
      header: ['항목', '값', '단위', '근거'],
      align: ['left', 'right', 'left', 'left'],
      rows: obs.map((o) => [o.item, o.value, o.unit, o.ref]),
    }
  }
  return {
    caption: `원본 관측값 · ${sites[0]} · ${dates[0]} ~ ${dates[dates.length - 1]}`,
    header: ['관측일', ...items.map((it) => `${it} (${unitOf.get(it)})`), '근거'],
    align: ['left', ...items.map((): Align => 'right'), 'left'],
    rows: dates.map((d) => {
      const day = obs.filter((o) => o.date === d)
      return [
        d,
        ...items.map((it) => day.find((o) => o.item === it)?.value ?? EMPTY),
        day.map((o) => o.ref).join(' '),
      ]
    }),
  }
}
