import { useLayoutEffect, useRef, useState } from 'react'
import type { Chart, EngineResponse } from '../../api'
import type { BotTurn } from '../../chat'
import { ProgressTime } from '../Answer'
import { answerStatus, generationReason, retryableAnswer, TASK } from '../../status'
import { splitBlocks, type Table } from '../../table'
import { ChartView } from '../Chart'
import { DataTable } from '../DataTable'
import { RichText } from '../RichText'
import { clock } from './format'
import dots from './icons/dots.svg'

/*
 * 인앱 말풍선 (Figma InApp/UserBubble, BotBubble, TableBubble, ChartBubble, GuideBubble, Typing).
 * 답의 글자·수치·근거 ID는 엔진 응답 그대로이고, 배치만 말풍선에 맞춘다.
 */

function Time({ at, className = 'inapp-time' }: { at: number | null; className?: string }) {
  return at === null ? null : (
    <time className={className} dateTime={new Date(at).toISOString()}>
      {clock(at)}
    </time>
  )
}

export function UserBubble({ text, at }: { text: string; at: number | null }) {
  return (
    <div className="inapp-bubble is-user">
      <p className="inapp-user-text">{text}</p>
      <Time at={at} className="inapp-time is-user" />
    </div>
  )
}

/** 한 날짜 관측 표(table.ts reshape: 항목 | 값 | 단위 | 근거)는 TableBubble 행으로 그린다. */
const isItemTable = (t: Table) => t.header.join('|') === '항목|값|단위|근거'

function ItemTable({ table }: { table: Table }) {
  return (
    <figure className="inapp-table-wrap">
      {/* 엔진 답이 표만 올 때도 어느 지점·날짜 값인지 보이게 기본 화면과 같은 표 제목을 둔다 */}
      {table.caption && <figcaption className="inapp-table-cap">{table.caption}</figcaption>}
      <div className="inapp-table" role="table" aria-label={table.caption ?? '관측값'}>
        <ItemRows rows={table.rows} />
      </div>
    </figure>
  )
}

function ItemRows({ rows }: { rows: string[][] }) {
  return (
    <>
      {rows.map(([item, value, unit, ref], i) => (
        <div key={i} className="inapp-table-row" role="row">
          <span className="inapp-table-item" role="cell">
            {item}
          </span>
          <span className="inapp-table-value" role="cell">
            <strong>{value}</strong>
            <small>{unit}</small>
          </span>
          <span className="inapp-table-ref" role="cell">
            <RichText text={ref} />
          </span>
        </div>
      ))}
    </>
  )
}

/** 답변 한 줄: 문장은 그대로, 마크다운 표는 말풍선 안 작은 표로. 표 앞뒤에 남는 빈 줄만 걷어낸다. */
function Line({ text }: { text: string }) {
  const blocks = splitBlocks(text)
    .map((b) => (b.kind === 'text' ? { ...b, text: b.text.replace(/^\s*\n|\n\s*$/g, '') } : b))
    .filter((b) => b.kind === 'table' || b.text.trim())
  return (
    <>
      {blocks.map((b, i) =>
        b.kind === 'text' ? (
          <p key={i} className="inapp-line">
            <RichText text={b.text} />
          </p>
        ) : isItemTable(b.table) ? (
          <ItemTable key={i} table={b.table} />
        ) : (
          <DataTable key={i} table={b.table} compact />
        ),
      )}
    </>
  )
}

function Plain({ response }: { response: EngineResponse }) {
  if (response.result_status === 'clarify' && response.clarification_questions.length > 0) {
    const context = response.message.split('\n').filter((l) => !response.clarification_questions.includes(l))
    return (
      <>
        {context.length > 0 && (
          <p className="inapp-line is-muted">
            <RichText text={context.join('\n')} />
          </p>
        )}
        {response.clarification_questions.map((q, i) => (
          <p key={i} className="inapp-line is-ask">
            {q}
          </p>
        ))}
        <p className="inapp-hint">빠진 내용만 답해 주시면 이어서 처리해요.</p>
      </>
    )
  }
  return (
    <>
      {response.message.split(/\n{2,}/).map((para, i) => (
        <p key={i} className="inapp-line">
          <RichText text={para} />
        </p>
      ))}
    </>
  )
}

/** 그래프 말풍선 (InApp/ChartBubble). 그림을 말풍선 안쪽 실제 폭으로 그려 축·수치 글자가 줄어들지 않게 한다. */
function ChartBubble({ chart, onChart }: { chart: Chart; onChart: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState<number>()
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const style = getComputedStyle(el)
    setWidth(Math.round(el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)))
    const watch = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)))
    watch.observe(el)
    return () => watch.disconnect()
  }, [])
  return (
    <div
      ref={ref}
      className="inapp-chart"
      role="button"
      tabIndex={0}
      aria-label={`${chart.site_name} ${chart.variable_name} 그래프 크게 보기`}
      onClick={onChart}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onChart()
        }
      }}
    >
      <ChartView chart={chart} width={width} />
    </div>
  )
}

/** 같은 문서·쪽을 가리키는 출처 줄은 근거 ID만 모아 한 줄로 보인다. 글자는 그대로 둔다. */
function mergeSources(lines: string[]) {
  const ids = new Map<string, string>()
  for (const line of lines) {
    const m = line.match(/^((?:\[[A-Z]\d+\])+)\s*(.+)$/s)
    const text = m ? m[2] : line
    ids.set(text, (ids.get(text) ?? '') + (m ? m[1] : ''))
  }
  return [...ids].map(([text, id]) => (id ? `${id} ${text}` : text))
}

export function AnswerBubble({ response, onChart, onEvidence, onRetry, busy }: {
  response: EngineResponse; onChart: () => void; onEvidence: () => void; onRetry: () => void; busy: boolean
}) {
  const s = response.sections
  const st = answerStatus(response)
  const unfinished = Object.entries(response.task_status ?? {}).filter(([, v]) => v !== 'complete')
  const detail =
    response.result_status === 'partial' && unfinished.length
      ? `완료하지 못한 작업: ${unfinished.map(([k]) => TASK[k] ?? k).join(', ')}`
      : null
  const wide = !!response.chart || !!s?.answer.some((l) => splitBlocks(l).some((b) => b.kind === 'table'))
  const at = Date.parse(response.created_at)
  // 관리지침은 그래프·판정을 먼저 보이고 바로 아래에서 조치와 출처를 읽게 한다.
  const guide = response.chart?.kind === 'guidance'
  const sources = guide ? mergeSources(s?.sources ?? []) : (s?.sources ?? [])
  const chart = response.chart && <ChartBubble chart={response.chart} onChart={onChart} />
  const notices = s?.notices.map((line, i) => (
    <p key={i} className="inapp-notice">
      <RichText text={line} />
    </p>
  ))

  return (
    <article className={`inapp-bubble is-bot ${wide ? 'is-wide' : ''}`} aria-label="엔진 답변">
      {st && (
        <p className={`inapp-status is-${st.tone}`}>
          {st.label}
          {detail && ` · ${detail}`}
        </p>
      )}
      {generationReason(response) && <p className="inapp-notice">{generationReason(response)}</p>}
      {s ? (
        <>
          {guide && chart}
          {s.answer.map((line, i) => (
            <Line key={i} text={line} />
          ))}
          {!guide && chart}
          {guide && sources.length > 0 && (
            <div className="inapp-guide-src">
              <strong>근거</strong>
              {sources.map((line, i) => (
                <p key={i}>
                  <RichText text={line} />
                </p>
              ))}
            </div>
          )}
          {notices}
        </>
      ) : (
        <Plain response={response} />
      )}
      {response.evidence_available && <button className="inapp-retry" type="button" onClick={onEvidence}>상세 근거</button>}
      {retryableAnswer(response) && <>
        <p className="inapp-hint">문의용 요청 번호 {response.engine_request_id || response.response_id}</p>
        <button type="button" className="inapp-retry" disabled={busy} onClick={onRetry}>다시 시도</button>
      </>}
      <div className="inapp-meta">
        {!guide && sources.length > 0 && (
          <span className="inapp-meta-src">
            출처 <RichText text={sources.join(' · ')} />
          </span>
        )}
        <Time at={Number.isNaN(at) ? null : at} />
      </div>
    </article>
  )
}

export function TypingBubble({ turn }: { turn: BotTurn }) {
  return (
    <div className="inapp-bubble is-bot is-typing" role="status">
      <img src={dots} alt="" className="inapp-dots" />
      <span>{turn.progress ?? '엔진 대화를 준비하는 중…'}<br /><ProgressTime turn={turn} /></span>
    </div>
  )
}

export function FailedBubble({ error, jobId, onRetry, disabled }: { error?: string; jobId?: string; onRetry: () => void; disabled: boolean }) {
  return (
    <div className="inapp-bubble is-bot" role="alert">
      <p className="inapp-status is-danger">처리 실패</p>
      <p className="inapp-line">{error ?? '요청을 처리하지 못했습니다.'}</p>
      {jobId && <small>문의용 작업 번호 {jobId}</small>}
      <button type="button" className="inapp-retry" onClick={onRetry} disabled={disabled}>
        다시 시도
      </button>
    </div>
  )
}

/** 새 대화의 첫 인사. 문구는 기본 화면 첫 화면과 같다. */
export function GreetingBubble({ onManual }: { onManual: () => void }) {
  return (
    <div className="inapp-bubble is-bot">
      <p className="inapp-line">
        <strong>어느 지점의 녹조가 궁금하세요?</strong>
      </p>
      <p className="inapp-line">등록 관측 자료, 지점별 TFT 예측, 조류경보제 운영 매뉴얼을 근거로 답합니다.</p>
      <button type="button" className="inapp-manual-btn" onClick={onManual}>
        매뉴얼 보기
      </button>
    </div>
  )
}
