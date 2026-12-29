import type { Chart } from '../api'
import { GuidanceChart } from './GuidanceChart'
import { IconChevron } from './Icons'

/*
 * Figma ChartCard · TimeseriesChart. 값은 엔진 결과(record.evidence)에서 온 것만 그린다.
 * - 세로축은 엔진의 단계 기준(STAGE_BOUNDS_LOG10)과 같은 log10(1 + 세포수) 눈금이라 0도 그릴 수 있다.
 * - 예측은 중앙값(q0.5)만 온다. 분위수 띠는 연구실 결정 전이라 그리지 않는다.
 * - 결측(엔진이 비운 행·보간한 입력)은 0으로 채우지 않고 선을 끊는다.
 * - 배경 띠는 상수원 구간 조류경보 기준(엔진 config)이며 참고용이다.
 */

// 관측값은 엔진 표시처럼 소수를 그대로 두고, 예측값은 엔진 표시처럼 정수로 반올림한다.
const obsText = (v: number) => v.toLocaleString('ko-KR', { maximumFractionDigits: 3 })
const fcText = (v: number) => Math.round(v).toLocaleString('ko-KR')
const md = (date: string) => date.slice(5)
const day = (date: string) => {
  const [y, m, d] = date.split('-').map(Number)
  return Date.UTC(y, m - 1, d)
}
const lg = (v: number) => Math.log10(1 + Math.max(v, 0))

/** 1000 → 1천, 10000 → 1만, 1000000 → 100만 */
function kor(v: number) {
  if (v >= 1e8) return `${v / 1e8}억`
  if (v >= 1e4) return `${v / 1e4}만`
  if (v >= 1e3) return `${v / 1e3}천`
  return String(v)
}

function forecastDays(c: Chart) {
  const f = c.forecasts[0]
  return c.asof && f ? Math.round((day(f.date) - day(c.asof)) / 86_400_000) : null
}

function chartSummary(c: Chart) {
  if (c.kind === 'guidance') return `질문에서 제시한 값 ${c.reported?.values.length ?? 0}개와 ${c.reported?.band ?? ''} 범위`
  const n = c.observed.length
  if (c.kind === 'observation') {
    const first = c.observed[0].date
    const last = c.observed[n - 1].date
    return `${first} ~ ${last.slice(0, 4) === first.slice(0, 4) ? md(last) : last} 관측 ${n}회`
  }
  if (c.kind === 'scenario') return `입력 관측 ${n}주와 기준·조건 변경 예측`
  const days = forecastDays(c)
  return `입력 관측 ${n}주와 ${days ?? ''}일 후 예측`
}

type Box = { x0: number; x1: number; y0: number; y1: number }

/** 날짜·값을 그림 좌표로 바꾼다. 예측이 있으면 오른쪽에 수치 글자 자리(기간의 reserve배)를 남긴다. */
function scales(c: Chart, box: Box, reserve = 0.4) {
  const dates = [...c.observed.map((p) => p.date), ...c.forecasts.map((p) => p.date)].map(day)
  const values = [...c.observed.map((p) => p.value), ...c.forecasts.map((p) => p.value)].filter(
    (v): v is number => v !== null,
  )
  const t0 = Math.min(...dates)
  const t1 = Math.max(...dates)
  const span = Math.max(t1 - t0, 86_400_000)
  const right = c.forecasts.length ? span * reserve : 0
  const lo = values.length ? Math.min(2, Math.floor(lg(Math.min(...values)))) : 2
  const hi = values.length ? Math.max(5, Math.ceil(lg(Math.max(...values)))) : 5
  const x = (date: string) => box.x0 + ((day(date) - t0) / (span + right)) * (box.x1 - box.x0)
  const y = (v: number) => box.y1 - ((lg(v) - lo) / (hi - lo)) * (box.y1 - box.y0)
  const yk = (k: number) => box.y1 - ((k - lo) / (hi - lo)) * (box.y1 - box.y0)
  return { x, y, yk, lo, hi }
}

/** 결측에서 끊기는 관측 선 */
function linePath(c: Chart, x: (d: string) => number, y: (v: number) => number) {
  let d = ''
  let pen = false
  for (const p of c.observed) {
    if (p.value === null) {
      pen = false
      continue
    }
    d += `${pen ? 'L' : 'M'}${x(p.date).toFixed(1)},${y(p.value).toFixed(1)}`
    pen = true
  }
  return d
}

function maxPoint(c: Chart) {
  let best: { date: string; value: number } | null = null
  for (const p of c.observed) if (p.value !== null && (!best || p.value > best.value)) best = { date: p.date, value: p.value }
  return best
}

/** 마지막 관측(기준일)에서 예측점까지 잇는 점선의 시작점 */
function lastObserved(c: Chart) {
  const last = c.observed[c.observed.length - 1]
  return last && last.value !== null ? { date: last.date, value: last.value } : null
}

/** 관리지침 그래프의 작은 그림: 제시한 값의 점만 순서대로 */
function GuidanceSpark({ values }: { values: number[] }) {
  const x = (i: number) => 6 + ((i + 0.5) / values.length) * 84
  const y = (v: number) => 30 - ((Math.min(Math.max(lg(v), 2), 5) - 2) / 3) * 24
  return (
    <svg className="spark" viewBox="0 0 96 36" aria-hidden>
      <path d={values.map((v, i) => `${i ? 'L' : 'M'}${x(i)},${y(v)}`).join('')} className="spark-line" />
      {values.map((v, i) => (
        <circle key={i} cx={x(i)} cy={y(v)} r={2.6} className="spark-dot" />
      ))}
    </svg>
  )
}

export function Sparkline({ chart }: { chart: Chart }) {
  if (chart.kind === 'guidance') return <GuidanceSpark values={chart.reported?.values ?? []} />
  const box = { x0: 6, x1: 90, y0: 6, y1: 30 }
  const { x, y } = scales(chart, box)
  const from = lastObserved(chart)
  const target = chart.forecasts.find((f) => f.role === 'changed') ?? chart.forecasts[0]
  const peak = chart.kind === 'observation' ? maxPoint(chart) : null
  return (
    <svg className="spark" viewBox="0 0 96 36" aria-hidden>
      <path d={linePath(chart, x, y)} className="spark-line" />
      {target && from && (
        <path
          d={`M${x(from.date)},${y(from.value)}L${x(target.date)},${y(target.value)}`}
          className="spark-line is-forecast"
        />
      )}
      {target && <circle cx={x(target.date)} cy={y(target.value)} r={2.6} className="spark-dot" />}
      {peak && <circle cx={x(peak.date)} cy={y(peak.value)} r={2.4} className="spark-dot" />}
    </svg>
  )
}

export function ChartCard({ chart, open, onOpen }: { chart: Chart; open: boolean; onOpen: () => void }) {
  return (
    <button
      type="button"
      className={`chart-card ${open ? 'is-open' : ''}`}
      aria-pressed={open}
      aria-label={`${chart.site_name} ${chart.variable_name} 그래프 열기`}
      onClick={onOpen}
    >
      <span className="spark-wrap">
        <Sparkline chart={chart} />
      </span>
      <span className="chart-card-text">
        <span className="chart-card-title">
          {chart.site_name} {chart.variable_name}
        </span>
        <span className="chart-card-sub">{chartSummary(chart)}</span>
      </span>
      <span className="chart-card-link">
        그래프 열기
        <IconChevron size={16} />
      </span>
    </button>
  )
}

/**
 * 그림 좌표계. 패널은 400×250을 화면 폭에 맞춰 늘이거나 줄인다.
 * width(px)를 주면 그 폭을 그대로 좌표로 써서 글자가 CSS 크기대로 보인다 (인앱 말풍선). 높이 비율은 패널과 같다.
 * 이때 좁은 폭에서도 예측 수치 글자(시나리오 약 75px, 예측 약 45px)가 들어오게 오른쪽 자리를 잡고,
 * 관측일 글자는 서로 겹치지 않을 만큼(약 50px 간격)만 쓴다.
 */
function frame(kind: Chart['kind'], width?: number) {
  if (!width) return { W: 400, H: 250, reserve: 0.4, most: 5, pad: 16 }
  const W = Math.round(Math.min(Math.max(width, 200), 400))
  const plot = W - 52
  const label = kind === 'scenario' ? 75 : kind === 'forecast' ? 45 : 0
  return {
    W,
    H: Math.round(W * 0.625),
    reserve: Math.max(0.4, label / (plot - label)),
    most: Math.max(2, Math.floor((plot - label) / 50) + 1),
    pad: 4,
  }
}

/** 패널의 큰 그래프 (Figma TimeseriesChart). 관리지침은 날짜 축이 없어 따로 그린다. */
export function ChartView({ chart, width }: { chart: Chart; width?: number }) {
  return chart.kind === 'guidance' ? <GuidanceChart chart={chart} width={width} /> : <TimeseriesChart chart={chart} width={width} />
}

function TimeseriesChart({ chart, width }: { chart: Chart; width?: number }) {
  const { W, H, reserve, most, pad } = frame(chart.kind, width)
  const box = { x0: 44, x1: W - 8, y0: 8, y1: H - 28 }
  const { x, y, yk, lo, hi } = scales(chart, box, reserve)
  const forecastKind = chart.kind !== 'observation'
  const from = lastObserved(chart)
  const base = chart.forecasts.find((f) => f.role === 'base')
  const changed = chart.forecasts.find((f) => f.role === 'changed')
  const peak = chart.kind === 'observation' ? maxPoint(chart) : null
  const missing = chart.observed.filter((p) => p.value === null)
  const imputed = chart.observed.filter((p) => p.imputed)
  const days = forecastDays(chart)

  // 배경 띠: [아래 끝, 첫 기준) [첫 기준, 둘째 기준) ... 를 그림 범위로 자른다.
  const edges = [lo, ...chart.bands.map((b) => lg(b.from)), hi]
  const bands = edges.slice(0, -1).flatMap((start, i) => {
    const a = Math.max(start, lo)
    const b = Math.min(edges[i + 1], hi)
    if (b <= a) return []
    const band = chart.bands[i - 1]
    return [{ i, top: yk(b), bottom: yk(a), label: band ? `${band.label} ${kor(band.from)} 이상` : null }]
  })

  // 가로축 글자: 관측일은 많으면 most개 안팎만, 예측일은 따로 표시한다.
  const obsDates = chart.observed.map((p) => p.date)
  const step = obsDates.length <= most ? 1 : Math.ceil((obsDates.length - 1) / (most - 1))
  const ticks = obsDates.filter((_, i) => i % step === 0 || (!forecastKind && i === obsDates.length - 1))
  const clampX = (v: number) => Math.min(Math.max(v, box.x0 + pad), box.x1 - pad)

  const refs = chart.forecasts.map((f) => f.ref).filter(Boolean).join('·')
  const firstRef = chart.observed[0]?.ref
  const lastRef = chart.observed[chart.observed.length - 1]?.ref
  const label = `${chart.site_name} ${chart.variable_name} 그래프. ${chartSummary(chart)}.`

  return (
    <section className="chart-view">
      <h3 className="chart-title">
        {chart.site_name} {chart.variable_name}
      </h3>
      <p className="chart-sub">
        {forecastKind ? '관측·예측' : '관측'}, {chart.unit}, 로그 눈금
      </p>

      <svg className="ts" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {bands.map((b) => (
          <g key={b.i}>
            <rect x={box.x0} y={b.top} width={box.x1 - box.x0} height={b.bottom - b.top} className={`band band-${b.i}`} />
            {b.label && b.bottom - b.top >= 18 && (
              <text x={box.x0 + 8} y={b.top + 15} className="band-label">
                {b.label}
              </text>
            )}
          </g>
        ))}
        {Array.from({ length: hi - lo + 1 }, (_, k) => lo + k).map((k) => (
          <text key={k} x={box.x0 - 6} y={yk(k) + 4} className="axis-label" textAnchor="end">
            {k === 0 ? '0' : kor(10 ** k)}
          </text>
        ))}
        <line x1={box.x0} x2={box.x1} y1={box.y1} y2={box.y1} className="axis-line" />

        {ticks.map((d) => (
          <text key={d} x={clampX(x(d))} y={H - 8} className="axis-label" textAnchor="middle">
            {md(d)}
          </text>
        ))}

        {forecastKind && base && (
          <>
            <line x1={x(base.date)} x2={x(base.date)} y1={box.y0} y2={box.y1} className="forecast-rule" />
            <text x={clampX(x(base.date))} y={H - 8} className="axis-label is-forecast" textAnchor="middle">
              {md(base.date)} 예측
            </text>
          </>
        )}

        <path d={linePath(chart, x, y)} className="obs-line" />
        {chart.observed.map((p) =>
          p.value === null ? (
            <circle key={p.date} cx={x(p.date)} cy={box.y1} r={3.2} className="dot-missing" />
          ) : (
            <circle key={p.date} cx={x(p.date)} cy={y(p.value)} r={2.6} className="dot-obs" />
          ),
        )}

        {peak && (
          <>
            <circle cx={x(peak.date)} cy={y(peak.value)} r={5.5} className="dot-peak" />
            <text
              x={x(peak.date)}
              y={y(peak.value) + (y(peak.value) < (box.y0 + box.y1) / 2 ? 20 : -12)}
              className="value-label is-blue"
              textAnchor={x(peak.date) > box.x1 - 80 ? 'end' : x(peak.date) < box.x0 + 80 ? 'start' : 'middle'}
            >
              최대 {obsText(peak.value)} ({md(peak.date)})
            </text>
          </>
        )}

        {forecastKind && from && (changed ?? base) && (
          <path
            d={`M${x(from.date)},${y(from.value)}L${x((changed ?? base)!.date)},${y((changed ?? base)!.value)}`}
            className="forecast-line"
          />
        )}
        {chart.kind === 'forecast' && base && (
          <>
            <circle cx={x(base.date)} cy={y(base.value)} r={4.5} className="dot-forecast" />
            <text x={x(base.date) + 10} y={y(base.value) - 4} className="value-label is-blue">
              <tspan>예측</tspan>
              <tspan x={x(base.date) + 10} dy={15}>
                {fcText(base.value)}
              </tspan>
            </text>
          </>
        )}
        {chart.kind === 'scenario' && base && changed && (
          <>
            <circle cx={x(base.date)} cy={y(base.value)} r={4.5} className="dot-base" />
            <circle cx={x(changed.date)} cy={y(changed.value)} r={4.5} className="dot-forecast" />
            <text x={x(base.date) + 10} y={Math.min(y(base.value), y(changed.value)) - 4} className="value-label">
              <tspan>기준 {fcText(base.value)}</tspan>
              <tspan x={x(base.date) + 10} dy={16} className="is-blue">
                변경 {fcText(changed.value)}
              </tspan>
            </text>
          </>
        )}
      </svg>

      <ul className="legend">
        <li>
          <span className="key key-line" aria-hidden />
          관측
        </li>
        {chart.kind === 'forecast' && (
          <li>
            <span className="key key-dot is-blue" aria-hidden />
            {days ?? ''}일 후 예측
          </li>
        )}
        {chart.kind === 'scenario' && (
          <>
            <li>
              <span className="key key-ring" aria-hidden />
              기준 예측
            </li>
            <li>
              <span className="key key-dot is-blue" aria-hidden />
              조건 변경 예측
            </li>
          </>
        )}
        {peak && (
          <li>
            <span className="key key-ring is-blue" aria-hidden />
            최댓값
          </li>
        )}
        {missing.length > 0 && (
          <li>
            <span className="key key-ring is-small" aria-hidden />
            결측
          </li>
        )}
        <li>
          <span className="key key-band" aria-hidden />
          경보 기준 (참고)
        </li>
      </ul>

      <div className="chart-notes">
        {forecastKind ? (
          <p>
            그래프 값은 이 답변의 엔진 결과(입력 관측: {chart.input_ref} 모델 입력, 예측: {refs})와 같습니다. 예측은
            중앙값만 표시합니다.
          </p>
        ) : (
          <p>
            그래프 값은 이 답변의 관측 행({firstRef}~{lastRef})과 같습니다. 결측은 0으로 채우지 않고 비웠습니다.
          </p>
        )}
        {chart.condition && <p>조건 변경: {chart.condition}</p>}
        {imputed.length > 0 && (
          <p>
            {imputed.map((p) => p.date).join(', ')} 입력은 엔진이 보간한 값이라 실제 관측이 아니어서 그리지 않았습니다.
          </p>
        )}
        <p>
          배경 띠는 상수원 구간 조류경보 기준(
          {chart.bands
            .filter((b) => lg(b.from) <= hi)
            .map((b) => `${b.label} ${kor(b.from)}`)
            .join(' · ')}{' '}
          {chart.unit} 이상)으로 참고용이며, 경보 발령 판단이 아닙니다.
          {!chart.site_alert && ` 이 지점은 ${chart.site_category}입니다.`}
        </p>
      </div>
    </section>
  )
}
