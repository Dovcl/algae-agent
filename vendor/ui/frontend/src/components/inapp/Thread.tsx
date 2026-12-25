import { Fragment, useEffect, useMemo, useRef, type ReactNode } from 'react'
import type { EngineResponse } from '../../api'
import type { Turn } from '../../chat'
import { BotAvatar } from './BotAvatar'
import { AnswerBubble, FailedBubble, GreetingBubble, TypingBubble, UserBubble } from './Bubbles'
import { dayKey, dayLabel, turnTime } from './format'

interface Props {
  turns: Turn[]
  busy: boolean
  /** 지난 대화를 다시 연 경우: 이어서 물으면 새 엔진 세션으로 시작한다는 안내 */
  resumed: boolean
  onRetry: (botId: string, question: string) => void
  onManual: () => void
  onPanel: (response: EngineResponse, tab: 'chart' | 'evidence') => void
}

function BotRow({ children }: { children: ReactNode }) {
  return (
    <div className="inapp-row is-bot">
      <BotAvatar size={32} />
      {children}
    </div>
  )
}

/** 1:1 채팅 메시지 목록. 메시지가 적으면 입력창 쪽(아래)에 붙는다. */
export function Thread({ turns, busy, resumed, onRetry, onManual, onPanel }: Props) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: 'smooth' })
  }, [turns])

  // 날짜가 바뀌는 첫 메시지 앞에만 날짜 칩을 둔다.
  const rows = useMemo(() => {
    const out: { t: Turn; at: number | null; chip: string | null }[] = []
    let lastDay: string | null = null
    for (const t of turns) {
      const at = turnTime(t)
      const day = at === null ? null : dayKey(at)
      out.push({ t, at, chip: day !== null && day !== lastDay ? dayLabel(at!) : null })
      if (day !== null) lastDay = day
    }
    return out
  }, [turns])

  return (
    <div className="inapp-messages" ref={ref}>
      <div className="inapp-thread">
        {turns.length === 0 && (
          <BotRow>
            <GreetingBubble onManual={onManual} />
          </BotRow>
        )}
        {rows.map(({ t, at, chip }) => {
          return (
            <Fragment key={t.id}>
              {chip && (
                <div className="inapp-date">
                  <span>{chip}</span>
                </div>
              )}
              {t.role === 'user' ? (
                <div className="inapp-row is-user">
                  <UserBubble text={t.text} at={at} />
                </div>
              ) : (
                <BotRow>
                  {t.state === 'pending' ? (
                    <TypingBubble turn={t} />
                  ) : t.state === 'failed' ? (
                    <FailedBubble error={t.error} jobId={t.jobId} onRetry={() => onRetry(t.id, t.question)} disabled={busy} />
                  ) : t.response ? (
                    <AnswerBubble response={t.response}
                      onChart={() => onPanel(t.response!, 'chart')} onEvidence={() => onPanel(t.response!, 'evidence')}
                      onRetry={() => onRetry(t.id, t.question)} busy={busy} />
                  ) : null}
                </BotRow>
              )}
            </Fragment>
          )
        })}
        {resumed && (
          <div className="inapp-date is-note">
            <span>지난 대화예요. 이어서 질문하면 새로 시작하므로 앞 대화의 지점·날짜는 이어지지 않아요.</span>
          </div>
        )}
      </div>
    </div>
  )
}
