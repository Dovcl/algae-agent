import { useEffect, useState } from 'react'
import { api, ApiError, type EngineResponse } from '../api'
import { evidenceParts, splitEvidence } from '../evidence'
import type { PanelTab } from './Answer'
import { ChartView } from './Chart'
import { DataTable } from './DataTable'
import { IconClose } from './Icons'
import { RichText } from './RichText'

interface Props {
  response: EngineResponse | null
  tab: PanelTab
  onTab: (tab: PanelTab) => void
  onClose: () => void
}

/**
 * 응답별로 저장된 근거 스냅샷을 보여 준다. 마지막 답변의 근거로 바뀌지 않는다.
 * 그래프가 있는 답변은 Figma D12·D14처럼 "그래프 | 상세 근거" 탭으로 나눈다.
 */
export function EvidencePanel({ response, tab: wanted, onTab, onClose }: Props) {
  const [state, setState] = useState<{ id: string; text?: string; error?: string } | null>(null)
  const id = response?.response_id

  useEffect(() => {
    if (!id) return
    let alive = true
    api
      .evidence(id)
      .then((r) => alive && setState({ id, text: r.evidence_text }))
      .catch((e: unknown) => alive && setState({ id, error: e instanceof ApiError && e.status === 404
        ? '이전 실행에서 받은 답변의 상세 근거가 서버에 남아 있지 않습니다.'
        : '근거를 불러오지 못했습니다. 서버에 다시 연결한 뒤 패널을 다시 열어 주세요.' }))
    return () => {
      alive = false
    }
  }, [id])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  if (!response) return null
  const current = state?.id === id ? state : null
  const chart = response.chart ?? null
  const tab: PanelTab = chart ? wanted : 'evidence'
  const title = tab === 'chart' ? '그래프' : '상세 근거'

  return (
    <>
      <div className="sheet-scrim" onClick={onClose} aria-hidden />
      <aside className="panel" aria-label={title}>
        <header className="panel-head">
          <span className="sheet-grip" aria-hidden />
          {chart && response.evidence_available ? (
            <div className="tabs" role="tablist" aria-label="패널 보기">
              {(['chart', 'evidence'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  role="tab"
                  aria-selected={tab === t}
                  className={`tab ${tab === t ? 'is-active' : ''}`}
                  onClick={() => onTab(t)}
                >
                  {t === 'chart' ? '그래프' : '상세 근거'}
                </button>
              ))}
            </div>
          ) : (
            <h2>{title}</h2>
          )}
          <span className="panel-head-space" />
          <button type="button" className="icon-btn" onClick={onClose} aria-label={`${title} 닫기`}>
            <IconClose />
          </button>
        </header>
        {tab === 'chart' && chart ? (
          <div className="panel-body">
            <ChartView chart={chart} />
          </div>
        ) : (
          <div className="panel-body">
          {!current && <p className="muted">근거를 불러오는 중…</p>}
          {current?.error && (
            <p className="error-text">
              {current.error}
            </p>
          )}
          {current?.text &&
            splitEvidence(current.text).map((b, i) => (
              <section key={i} className="ev-block">
                {b.title && b.title !== '상세 근거' && <h3>{b.title}</h3>}
                {evidenceParts(b.body).map((p, j) =>
                  p.kind === 'table' ? (
                    <DataTable key={j} table={p.table} compact />
                  ) : p.kind === 'heading' ? (
                    <h4 key={j} className="ev-sub">
                      {p.text}
                    </h4>
                  ) : (
                    <div key={j} className="ev-text">
                      <RichText text={p.text} />
                    </div>
                  ),
                )}
              </section>
            ))}
          {current?.text && (
            <p className="panel-note">
              엔진의 근거 문자열을 [제목] 줄 기준으로 나눠 보여 줍니다. 표와 모델 입력은 표로 그리며, 글자는 바꾸지
              않습니다.
            </p>
          )}
          </div>
        )}
      </aside>
    </>
  )
}
