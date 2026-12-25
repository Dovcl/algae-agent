import { useState, type ReactNode } from 'react'
import { IconChevron } from '../Icons'
import { DATES, forecastNote, type ManualSite } from './data'
import { addDays, canLookup, isBaseDate, korean, monthCells, monthOf, shiftMonth } from './dates'
import { DateFlow, Row } from './parts'

const LAST = DATES.observation.last

interface Props {
  site: ManualSite
  date: string
  onDate: (iso: string) => void
  month: string
  onMonth: (month: string) => void
  next: ReactNode
}

export function DatesPage({ site, date, onDate, month, onMonth, next }: Props) {
  return (
    <>
      <div className="manual-dates">
        <div className="manual-dates-head">
          <h2>날짜</h2>
          <p className="manual-lead">월요일만 고를 수 있습니다.</p>
        </div>
        <Calendar site={site} date={date} onDate={onDate} month={month} onMonth={onMonth} />
        <div className="manual-dates-text">
          <div>
            <p><strong>조회일</strong><span>지난 관측값을 볼 날</span></p>
            <p>{korean(site.firstDate)}부터</p>
            <p>{korean(LAST)}까지</p>
          </div>
          <div>
            <p><strong>기준일</strong><span>이날의 7일 후를 예측</span></p>
            {site.forecast ? (
              <>
                <p>{korean(DATES.base.first)}부터</p>
                <p>{korean(DATES.base.last)}까지</p>
              </>
            ) : (
              <p>{forecastNote(site)}</p>
            )}
          </div>
          <p className="manual-dates-note">
            {site.name}의 날짜입니다. 시작일은 지점마다 다르고, 가장 이른 곳은 {korean(DATES.observation.earliest)}부터입니다.
          </p>
        </div>
      </div>
      <div className="manual-rows">
        <Row title="기준일을 2023년 7월 3일로 잡으면">
          <DateFlow
            steps={[
              { date: '6월 26일', role: '첫째 입력', note: '첫 번째 주간 입력입니다.' },
              { date: '7월 3일', role: '기준일', note: '두 번째 주간 입력입니다. 최근 2주는 이 날짜를 포함합니다.' },
              { date: '7월 10일', role: '예측하는 날', note: '이 날짜의 예보 입력으로 세포수를 계산합니다.' },
            ]}
          />
        </Row>
        <Row title="값이 비어 있을 때">
          <p>
            등록된 변수라도 그 주의 값이 비어 있을 수 있습니다. 빈 값과 0은 다릅니다. 다른 월요일을 넣거나 “칠서의 2023년 6월
            수온 평균을 알려줘”처럼 기간으로 물어보세요.
          </p>
        </Row>
        <Row title="가장 최근 값을 볼 때">
          <p>
            “칠서의 가장 최근 유해남조류 세포수 관측값을 알려줘”라고 묻고, 답변에 나온 날짜를 확인하세요. 자료의 마지막 주는
            2023년 12월 25일이라 오늘의 값은 볼 수 없습니다.
          </p>
        </Row>
        <Row title="마지막 주를 예측할 때">
          <p>
            2023년 12월 25일의 예측값이 필요하면 기준일을 12월 18일로 넣으세요. 12월 25일을 기준일로 쓰면 다음 주 예보 자료가
            없어 계산이 멈춥니다.
          </p>
        </Row>
        <Row title="2021년까지의 날짜로 예측할 때">
          <p>
            “학습 기간 내 재현 실험으로”라고 함께 적으세요. 지점 자료와 날짜 요건을 충족해야 하며, 결과는 모델이 학습한 기간의
            출력입니다.
          </p>
        </Row>
        <Row title="관리 질문의 날짜">
          <p>
            관측 상황을 직접 적으면 날짜 없이도 물어볼 수 있습니다. 과거 시점의 문서로 답을 받고 싶으면 문서 기준일도 적으세요.
            당시 쓸 수 있던 문서에 따라 답변 범위가 달라집니다.
          </p>
        </Row>
      </div>
      {next}
    </>
  )
}

function Calendar({ site, date, onDate, month, onMonth }: Omit<Props, 'next'>) {
  const [picking, setPicking] = useState(false)
  const first = monthOf(site.firstDate)
  const last = monthOf(LAST)
  const [year, monthNo] = month.split('-').map(Number)
  const base = isBaseDate(site, date)
  const target = base ? addDays(date, 7) : null
  const clamp = (m: string) => (m < first ? first : m > last ? last : m)
  const firstYear = Number(first.slice(0, 4))
  const years = Array.from({ length: Number(last.slice(0, 4)) - firstYear + 1 }, (_, i) => firstYear + i)
  const monthId = (y: number, m: number) => `${y}-${String(m).padStart(2, '0')}`

  return (
    <div className="manual-cal">
      <div className="manual-cal-head">
        <button type="button" className="manual-cal-title" aria-expanded={picking} onClick={() => setPicking((v) => !v)}>
          {year}년 {monthNo}월
        </button>
        <button type="button" className="icon-btn is-prev" aria-label="이전 달" disabled={month <= first} onClick={() => onMonth(shiftMonth(month, -1))}>
          <IconChevron />
        </button>
        <button type="button" className="icon-btn" aria-label="다음 달" disabled={month >= last} onClick={() => onMonth(shiftMonth(month, 1))}>
          <IconChevron />
        </button>
      </div>
      {picking ? (
        <div className="manual-cal-pick">
          <div role="group" aria-label="연도">
            {years.map((y) => (
              <button key={y} type="button" aria-pressed={y === year} onClick={() => onMonth(clamp(monthId(y, monthNo)))}>
                {y}년
              </button>
            ))}
          </div>
          <div role="group" aria-label="월">
            {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => {
              const id = monthId(year, m)
              return (
                <button
                  key={m}
                  type="button"
                  aria-pressed={m === monthNo}
                  disabled={id < first || id > last}
                  onClick={() => {
                    onMonth(id)
                    setPicking(false)
                  }}
                >
                  {m}월
                </button>
              )
            })}
          </div>
        </div>
      ) : (
        <div className="manual-cal-grid">
          {['일', '월', '화', '수', '목', '금', '토'].map((d) => (
            <span key={d} className={`manual-cal-week ${d === '월' ? 'is-mon' : ''}`}>{d}</span>
          ))}
          {monthCells(month).map((iso, i) => {
            if (!iso) return <span key={`blank-${i}`} />
            const day = Number(iso.slice(8))
            const selected = iso === date
            const isTarget = iso === target
            const tag = selected ? (base ? '기준일' : '조회일') : isTarget ? '7일 후' : null
            return (
              <div key={iso} className="manual-cal-cell">
                {canLookup(site, iso) ? (
                  <button
                    type="button"
                    className={selected ? 'is-selected' : isTarget ? 'is-target' : ''}
                    aria-pressed={selected}
                    aria-label={`${korean(iso)}${tag ? `, ${tag}` : ''}`}
                    onClick={() => onDate(iso)}
                  >
                    {day}
                  </button>
                ) : (
                  <span className="manual-cal-off">{day}</span>
                )}
                {tag && <small aria-hidden>{tag}</small>}
              </div>
            )
          })}
        </div>
      )}
      <ul className="manual-cal-legend">
        <li><span className="is-selected" aria-hidden />{base ? '고른 기준일' : '고른 조회일'}</li>
        {base && <li><span className="is-target" aria-hidden />예측하는 날</li>}
        <li><span className="is-open" aria-hidden />고를 수 있는 월요일</li>
        <li><span className="manual-cal-off" aria-hidden>13</span>고를 수 없는 날</li>
      </ul>
    </div>
  )
}
