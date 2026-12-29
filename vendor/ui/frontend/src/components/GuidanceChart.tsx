import type { Chart } from '../api'

/*
 * 관리지침 답변의 그래프와 판정. 질문에서 제시한 연속 측정값을 경보 기준 범위와 견준다.
 * 값·단계·현재 상태는 엔진 규칙 결과(record.evidence.rule)에서 온 것만 쓴다. 실측 조회값이 아니다.
 */

const LO = 2
const HI = 5
const num = (v: number) => v.toLocaleString('ko-KR', { maximumFractionDigits: 3 })
const TICKS: [number, string][] = [
  [2, '100'],
  [3, '1천'],
  [4, '1만'],
  [5, '10만'],
]

function rangeOf(chart: Chart) {
  const i = chart.bands.findIndex((b) => b.label === chart.reported?.band)
  return { from: chart.bands[i]?.from ?? null, to: chart.bands[i + 1]?.from ?? null }
}

export function GuidanceChart({ chart, width }: { chart: Chart; width?: number }) {
  const reported = chart.reported
  if (!reported) return null
  const W = Math.round(Math.min(Math.max(width ?? 400, 200), 720))
  const H = Math.round(Math.min(W * 0.625, 250))
  const box = { x0: 44, x1: W - 8, y0: 30, y1: H - 26 }
  const { values, band } = reported
  const { from, to } = rangeOf(chart)
  const logs = values.map((v) => Math.log10(Math.max(v, 1)))
  const lo = Math.min(LO, Math.floor(Math.min(...logs)))
  const hi = Math.max(HI, Math.ceil(Math.max(...logs)))
  const yk = (k: number) => box.y1 - ((k - lo) / (hi - lo)) * (box.y1 - box.y0)
  const x = (i: number) => box.x0 + ((i + 0.5) / values.length) * (box.x1 - box.x0)
  const ticks = TICKS.filter(([k]) => k >= lo && k <= hi)
  const range = from === null ? '' : `${num(from)} 이상${to === null ? '' : `~${num(to)} 미만`}`
  const top = to === null ? box.y0 : yk(Math.min(Math.log10(to), hi))
  const bottom = from === null ? box.y1 : yk(Math.max(Math.log10(from), lo))
  const label = `${chart.site_name} ${chart.variable_name}. 질문에서 제시한 값 ${values.map(num).join(', ')} ${chart.unit}. ${band} 범위 ${range}.`

  return (
    <section className="chart-view">
      <h3 className="chart-title">
        {chart.site_name} {chart.variable_name}
      </h3>
      <p className="chart-sub">질문에서 제시한 값, 로그 눈금</p>
      <svg className="ts" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        <text x={0} y={12} className="axis-label">
          {chart.variable_name}({chart.unit})
        </text>
        <rect x={box.x0} y={box.y0} width={box.x1 - box.x0} height={box.y1 - box.y0} className="band band-0" />
        <rect x={box.x0} y={top} width={box.x1 - box.x0} height={bottom - top} className="band band-1" />
        <text x={box.x0 + 8} y={top + 15} className="band-label">
          {band} {range}
        </text>
        {ticks.map(([k, text]) => (
          <text key={k} x={box.x0 - 6} y={yk(k) + 4} className="axis-label" textAnchor="end">
            {text}
          </text>
        ))}
        <line x1={box.x0} x2={box.x1} y1={box.y1} y2={box.y1} className="axis-line" />
        <path d={logs.map((k, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${yk(k).toFixed(1)}`).join('')} className="obs-line" />
        {values.map((v, i) => (
          <g key={i}>
            <circle cx={x(i)} cy={yk(logs[i])} r={4.5} className="dot-forecast" />
            <text x={x(i)} y={yk(logs[i]) + 19} className="value-label is-blue" textAnchor="middle">
              {num(v)}
            </text>
            <text x={x(i)} y={H - 7} className="axis-label" textAnchor="middle">
              {i + 1}차 조사
            </text>
          </g>
        ))}
      </svg>
      <ul className="legend">
        <li>
          <span className="key key-dot is-blue" aria-hidden />
          질문에서 제시한 값
        </li>
        <li>
          <span className="key key-band is-attention" aria-hidden />
          {band} 범위{reported.table && ` (매뉴얼 ${reported.table})`}
        </li>
      </ul>
      <Verdict chart={chart} />
    </section>
  )
}

/** 질문이 가정한 상태와 입력값으로 내린 판단을 나눠 보인다. 엔진은 현재 상태가 '없음'이고 요건을 채운 때만 이 값을 보낸다. */
function Verdict({ chart }: { chart: Chart }) {
  const r = chart.reported!
  return (
    <dl className="verdict">
      <div>
        <dt>질문에서 가정한 현재 상태</dt>
        <dd>미발령</dd>
      </div>
      <div>
        <dt>입력값에 따른 판단</dt>
        <dd>
          {r.values.length}회 연속 {r.band} 범위에 해당하여 신규 발령 요건 충족
        </dd>
      </div>
    </dl>
  )
}
