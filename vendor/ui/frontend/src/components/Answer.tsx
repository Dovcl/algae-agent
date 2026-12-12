import { useEffect, useState } from 'react'
import type { EngineResponse } from '../api'
import type { BotTurn } from '../chat'
import { answerStatus, generationReason, retryableAnswer, TASK } from '../status'
import { ChartCard } from './Chart'
import { AnswerLine } from './DataTable'
import { IconCode, IconDoc, Spinner } from './Icons'
import { RichText } from './RichText'

function StatusLabel({ tone, label, detail }: { tone: string; label: string; detail?: string }) {
  return (
    <p className={`status status-${tone}`}>
      <span className="status-dot" aria-hidden />
      <strong>{label}</strong>
      {detail && <span className="status-detail">{detail}</span>}
    </p>
  )
}

export function Pending({ turn }: { turn: BotTurn }) {
  return (
    <div className="progress" role="status">
      <Spinner />
      <span>{turn.progress ?? '엔진 대화를 준비하는 중…'}</span>
      <ProgressTime turn={turn} />
    </div>
  )
}

export function Failed({ error, jobId, onRetry, disabled }: { error?: string; jobId?: string; onRetry: () => void; disabled: boolean }) {
  return (
    <div className="answer" role="alert">
      <StatusLabel tone="danger" label="처리 실패" />
      <p className="answer-line">{error ?? '요청을 처리하지 못했습니다.'}</p>
      {jobId && <small>문의용 작업 번호 {jobId}</small>}
      <div className="actions">
        <button type="button" className="btn btn-secondary" onClick={onRetry} disabled={disabled}>
          다시 시도
        </button>
      </div>
    </div>
  )
}

/** "지점: 칠서 · 기준일: 2023-06-12" 같은 기준 줄을 표의 행으로 나눈다. 글자는 바꾸지 않는다. */
function criteriaRows(lines: string[]) {
  const rows: { key: string; value: string }[] = []
  for (const line of lines) {
    let last: { key: string; value: string } | null = null
    for (const part of line.split(' · ')) {
      const m = part.match(/^([^:：]{1,14})[:：]\s*(.+)$/)
      if (m) {
        last = { key: m[1].trim(), value: m[2].trim() }
        rows.push(last)
      } else if (last) {
        last.value += ` · ${part}`
      } else {
        last = { key: '', value: part }
        rows.push(last)
      }
    }
  }
  const seen = new Set<string>()
  return rows.filter((r) => {
    const k = `${r.key}|${r.value}`
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })
}

export type PanelTab = 'chart' | 'evidence'

interface Props {
  response: EngineResponse
  onRetry: () => void
  busy: boolean
  onPanel: (r: EngineResponse, tab: PanelTab) => void
  /** 오른쪽 패널이 이 답변의 어느 탭으로 열려 있는지 (닫혀 있으면 null) */
  openTab: PanelTab | null
}

export function Answer({ response, onPanel, openTab, onRetry, busy }: Props) {
  const evidenceOpen = openTab === 'evidence'
  const [raw, setRaw] = useState(false)
  const s = response.sections
  const st = answerStatus(response)
  const tasks = response.task_status ?? {}
  const unfinished = Object.entries(tasks).filter(([, v]) => v !== 'complete')
  const detail =
    response.result_status === 'partial' && unfinished.length
      ? `완료하지 못한 작업: ${unfinished.map(([k]) => TASK[k] ?? k).join(', ')}`
      : undefined

  return (
    <article className="answer" aria-label="엔진 답변">
      {st && <StatusLabel tone={st.tone} label={st.label} detail={detail} />}
      {generationReason(response) && <p className="notice">{generationReason(response)}</p>}

      {raw || !s ? (
        <Plain response={response} raw={raw} />
      ) : (
        <>
          <div className="answer-body">
            {s.answer.map((line, i) => (
              <AnswerLine key={i} text={line} />
            ))}
          </div>

          {response.chart && (
            <ChartCard
              chart={response.chart}
              open={openTab === 'chart'}
              onOpen={() => onPanel(response, 'chart')}
            />
          )}

          {s.criteria.length > 0 && (
            <dl className="criteria">
              {criteriaRows(s.criteria).map((r, i) => (
                <div key={i} className="criteria-row">
                  <dt>{r.key}</dt>
                  <dd>
                    <RichText text={r.value} />
                  </dd>
                </div>
              ))}
            </dl>
          )}

          {s.notices.length > 0 && (
            <div className="notice">
              <p className="notice-title">주의 · 자료 한계</p>
              {s.notices.map((line, i) => (
                <p key={i}>
                  <RichText text={line} />
                </p>
              ))}
            </div>
          )}

          <div className="sources">
            <span className="sources-label">출처</span>
            <div>
              {(s.sources.length ? s.sources : ['사용 가능한 원본 근거 없음']).map((line, i) => (
                <p key={i}>
                  <RichText text={line} />
                </p>
              ))}
            </div>
          </div>
        </>
      )}

      {retryableAnswer(response) && (
        <div className="actions">
          <span>문의용 요청 번호 {response.engine_request_id || response.response_id}</span>
          <button type="button" className="action" disabled={busy} onClick={onRetry}>다시 시도</button>
        </div>
      )}
      {(response.evidence_available || s) && (
        <div className="actions">
          {response.evidence_available && (
            <button
              type="button"
              className={`action ${evidenceOpen ? 'is-active' : ''}`}
              aria-pressed={evidenceOpen}
              onClick={() => onPanel(response, 'evidence')}
            >
              <IconDoc size={16} />
              상세 근거
            </button>
          )}
          {s && (
            <button type="button" className="action" aria-pressed={raw} onClick={() => setRaw((v) => !v)}>
              <IconCode size={16} />
              {raw ? '카드로 보기' : '엔진 원문'}
            </button>
          )}
        </div>
      )}
    </article>
  )
}

function Plain({ response, raw }: { response: EngineResponse; raw: boolean }) {
  if (raw) {
    // 엔진 원문은 터미널 구분선만 빼고 그대로 보여 준다.
    return <pre className="raw">{response.screen_text.replace(/^─+$/gm, '').trim()}</pre>
  }
  if (response.result_status === 'clarify' && response.clarification_questions.length > 0) {
    const context = response.message.split('\n').filter((l) => !response.clarification_questions.includes(l))
    return (
      <div className="answer-body">
        {context.length > 0 && (
          <p className="answer-line muted">
            <RichText text={context.join('\n')} />
          </p>
        )}
        {response.clarification_questions.map((q, i) => (
          <p key={i} className="answer-line ask">
            {q}
          </p>
        ))}
        <p className="hint">아래 입력창에 빠진 내용만 답하면 이어서 처리합니다.</p>
      </div>
    )
  }
  return (
    <div className="answer-body">
      {response.message.split(/\n{2,}/).map((para, i) => (
        <p key={i} className="answer-line">
          <RichText text={para} />
        </p>
      ))}
    </div>
  )
}

/** 클라이언트 표시용 시계. 경과 시간은 네트워크/엔진 완료를 뜻하지 않는다. */
export function ProgressTime({ turn }: { turn: BotTurn }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(tick)
  }, [])
  if (!turn.submittedAt) return null
  const seconds = Math.max(0, Math.floor((now - turn.submittedAt) / 1000))
  const duration = (s: number) => s < 60 ? `${s}초` : `${Math.floor(s / 60)}분 ${s % 60}초`
  const stageAge = turn.stageStartedAt ? Math.floor((now - Date.parse(turn.stageStartedAt)) / 1000) : 0
  let remaining = ''
  if (turn.startedAt && turn.expectedSeconds) {
    const working = Math.max(0, Math.floor((now - Date.parse(turn.startedAt)) / 1000))
    const [low, high] = turn.expectedSeconds
    remaining = working >= high ? ' · 이전 질문보다 오래 걸리고 있습니다' :
      ` · 예상 잔여 ${duration(Math.max(0, low - working))}~${duration(high - working)}`
  }
  return (
    <small aria-live="off">
      질문 후 {duration(seconds)}{stageAge >= 10 && ` · 현재 단계 ${duration(stageAge)}`}{remaining}
      {turn.modelColdAtStart && <><br />첫 추론에 모델 로딩 시간이 포함됩니다.</>}
    </small>
  )
}
