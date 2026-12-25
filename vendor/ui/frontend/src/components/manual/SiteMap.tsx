import { useLayoutEffect, useRef, useState } from 'react'
import detailRaw from './assets/map-detail.svg?raw'
import nationalRaw from './assets/map-national.svg?raw'
import { inFilter, SITES, type ManualSite, type MapArea, type SiteFilter } from './data'
import { LABELS, MAP_SIZE, MOVED, PLACES, SHARED_LABEL, VIEWS } from './mapData'

// 앱의 CSS 변수가 닿도록 <img> 대신 <svg> 안에 넣는다. 파일 내용은 그대로 두고 바깥 <svg> 태그만 벗긴다.
const inner = (raw: string) => ({ __html: raw.slice(raw.indexOf('>', raw.indexOf('<svg')) + 1, raw.lastIndexOf('</svg>')) })
const DETAIL = inner(detailRaw)
const NATIONAL = inner(nationalRaw)

interface Props {
  area: MapArea
  filter: SiteFilter
  selected: ManualSite
  compact: boolean
  onSelect: (s: ManualSite) => void
}

export function SiteMap({ area, filter, selected, compact, onSelect }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const size = compact ? 'compact' : 'wide'
  const [baseW, baseH] = MAP_SIZE[size]
  const [width, setWidth] = useState<number>(baseW)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const observer = new ResizeObserver(([e]) => e.contentRect.width > 0 && setWidth(e.contentRect.width))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const [vx, vy, vw, vh] = VIEWS[size][area]
  const unit = vw / width // 화면 1px에 해당하는 지도 길이. 점·라벨 크기를 일정하게 유지한다.
  const height = (width * baseH) / baseW
  const at = (s: { x: number; y: number }) => ({ left: (s.x - vx) / unit, top: (s.y - vy) / unit })

  const national = area === '전국'
  // 조회만 → 예측 가능 → 고른 지점 순서로 그려 고른 점이 맨 위에 온다. 고른 지점은 필터와 관계없이 남긴다.
  const rank = (s: ManualSite) => (s === selected ? 2 : s.forecast ? 1 : 0)
  const dots = SITES.filter((s) => (inFilter(s, filter) || s === selected) && (national || s.river === area)).sort(
    (a, b) => rank(a) - rank(b),
  )

  const shared = !compact && area === '한강'
  const labels = dots.flatMap((s) => {
    const active = s === selected
    // 전국과 인앱 한강은 점이 촘촘해 고른 지점 이름만 보인다.
    if (!active && (national || (compact && area === '한강'))) return []
    if (shared && s.name === SHARED_LABEL.other && !active) return []
    if (shared && s.name === SHARED_LABEL.site && selected.name === SHARED_LABEL.other) return []
    const spot = LABELS[size][shared && s.name === SHARED_LABEL.other ? SHARED_LABEL.site : s.name]
    let offset: readonly [number, number]
    if (active && national) offset = [0, -30]
    else if (active && compact && area === '한강') offset = [0, 24]
    else if (active && area !== '한강') offset = [0, -26.5]
    else offset = spot ?? [0, -19.5]
    const text = shared && !active && s.name === SHARED_LABEL.site ? `${SHARED_LABEL.site}, ${SHARED_LABEL.other}` : s.name
    return [{ s, active, offset, text }]
  })

  return (
    <div className={`manual-map ${area === '전국' ? '' : 'is-zoomed'}`} ref={ref} style={{ aspectRatio: `${baseW} / ${baseH}` }}>
      <svg viewBox={`${vx} ${vy} ${vw} ${vh}`} role="img" aria-label={`${area} 지점 지도. 고른 지점: ${selected.name}`}>
        <g dangerouslySetInnerHTML={national ? NATIONAL : DETAIL} />
        {labels.map(({ s, offset }) =>
          shared && Math.abs(offset[1]) > 15 ? (
            <line
              key={s.code}
              className="manual-map-leader"
              x1={s.x}
              y1={s.y}
              x2={s.x + offset[0] * unit}
              y2={s.y + offset[1] * unit}
            />
          ) : null,
        )}
        {dots.map((s) => (
          <g key={s.code} className="manual-map-dot" onClick={() => onSelect(s)}>
            <title>{s.name}</title>
            <circle cx={s.x} cy={s.y} r={10 * unit} className={s === selected ? 'is-halo' : 'is-hit'} />
            <circle
              cx={s.x}
              cy={s.y}
              r={(s.forecast ? 4.5 : 4) * unit}
              strokeWidth={(s.forecast ? 1 : 2) * unit}
              className={s.forecast ? 'is-filled' : 'is-open'}
            />
          </g>
        ))}
      </svg>
      <div className="manual-map-labels" aria-hidden>
        {PLACES[size][area]?.map(([name, x, y]) => (
          <span
            key={name}
            className={`manual-map-place ${national ? 'is-river' : ''}`}
            style={{ left: (x * width) / baseW, top: (y * height) / baseH }}
          >
            {name}
          </span>
        ))}
        {labels.map(({ s, active, offset, text }) => {
          const p = at(s)
          return (
            <span
              key={s.code}
              className={`manual-map-label ${active ? 'is-active' : ''}`}
              style={{ left: p.left + offset[0], top: p.top + offset[1] }}
              onClick={() => onSelect(s)}
            >
              {text}
            </span>
          )
        })}
      </div>
    </div>
  )
}

/** 채수 위치가 바뀐 4곳: 이전 위치(빈 점)에서 지금 위치(채운 점)까지 */
export function MovedMaps({ compact }: { compact: boolean }) {
  const [boxW, boxH] = compact ? [173, 140] : [245, 170] // Figma의 칸 크기(px)
  const w = 19 // 칸 하나에 담는 지도 폭
  const h = (w * boxH) / boxW
  const unit = w / boxW
  return (
    <div className="manual-moved">
      <svg className="manual-defs" aria-hidden>
        <symbol id="manual-map-detail" viewBox="0 0 604 624" overflow="visible">
          <g dangerouslySetInnerHTML={DETAIL} />
        </symbol>
      </svg>
      {MOVED.map((m) => {
        const s = SITES.find((x) => x.name === m.name)!
        return (
          <figure key={m.name}>
            <svg
              viewBox={`${(m.x + s.x - w) / 2} ${(m.y + s.y - h) / 2} ${w} ${h}`}
              role="img"
              aria-label={`${m.name} 채수 위치 이동`}
            >
              <use href="#manual-map-detail" x="0" y="0" width="604" height="624" />
              <line
                className="manual-moved-line"
                x1={m.x}
                y1={m.y}
                x2={s.x}
                y2={s.y}
                strokeWidth={1.5 * unit}
                strokeDasharray={`${4 * unit} ${3 * unit}`}
              />
              <circle className="is-open" cx={m.x} cy={m.y} r={6 * unit} strokeWidth={1.5 * unit} />
              <circle className="is-filled" cx={s.x} cy={s.y} r={6.5 * unit} strokeWidth={unit} />
            </svg>
            <figcaption>
              <strong>{m.name}</strong>
              <span>약 {m.km}km 이동</span>
            </figcaption>
          </figure>
        )
      })}
    </div>
  )
}
