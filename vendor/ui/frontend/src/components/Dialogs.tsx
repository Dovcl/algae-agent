import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Site } from '../api'
import { EXAMPLES } from '../examples'
import { IconClose, IconSearch } from './Icons'

function Dialog({ title, sub, onClose, children }: { title: string; sub?: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null
    ref.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      prev?.focus()
    }
  }, [onClose])
  return (
    <div className="dialog-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref}>
        <header className="dialog-head">
          <div>
            <h2>{title}</h2>
            {sub && <p>{sub}</p>}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="닫기">
            <IconClose />
          </button>
        </header>
        {children}
      </div>
    </div>
  )
}

export function SitesDialog({
  sites,
  error,
  onPick,
  onClose,
}: {
  sites: Site[] | null
  error: string | null
  onPick: (name: string) => void
  onClose: () => void
}) {
  const [q, setQ] = useState('')
  const groups = useMemo(() => {
    const term = q.trim()
    const map = new Map<string, Site[]>()
    for (const s of sites ?? []) {
      const names = [s.name, ...s.aliases]
      if (term && !names.some((n) => n.includes(term))) continue
      map.set(s.river || '기타', [...(map.get(s.river || '기타') ?? []), s])
    }
    return [...map.entries()]
  }, [sites, q])

  return (
    <Dialog
      title={sites ? `지원 지점 ${sites.length}곳` : '지원 지점'}
      sub="누르면 입력창에 지점 이름을 넣습니다. 지점 해석은 엔진이 합니다."
      onClose={onClose}
    >
      <label className="search">
        <IconSearch size={18} />
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="지점 이름으로 찾기 (예: 칠서, 함안보)" />
      </label>
      <p className="legend">
        <span className="legend-item">
          <span className="legend-box is-alert" aria-hidden />
          조류경보제 운영지점 (경보 발령 대상)
        </span>
        <span className="legend-item">
          <span className="legend-box" aria-hidden />
          조류관찰지점 (보, 발령 지점 아님)
        </span>
      </p>
      {error && <p className="error-text">지점 목록을 불러오지 못했습니다. ({error})</p>}
      {!sites && !error && <p className="muted">불러오는 중…</p>}
      {sites && groups.length === 0 && <p className="muted">찾는 지점이 없습니다.</p>}
      <div className="site-groups">
        {groups.map(([river, list]) => (
          <section key={river}>
            <h3>{river}</h3>
            <div className="chips">
              {list.map((s) => {
                const label = s.aliases[0] ?? s.name
                return (
                  <button
                    type="button"
                    key={s.code}
                    className={`site-chip ${s.kind.startsWith('조류경보제') ? 'is-alert' : ''}`}
                    title={`${s.name} · ${s.kind}`}
                    onClick={() => onPick(label)}
                  >
                    {label}
                  </button>
                )
              })}
            </div>
          </section>
        ))}
      </div>
    </Dialog>
  )
}

export function ExamplesDialog({ onPick, onClose }: { onPick: (text: string) => void; onClose: () => void }) {
  return (
    <Dialog title="질문 예시" sub="누르면 입력창에 넣습니다. 지점·날짜를 바꿔서 보내 보세요." onClose={onClose}>
      <Suggestions onPick={onPick} />
    </Dialog>
  )
}

export function Suggestions({ onPick }: { onPick: (text: string) => void }) {
  return (
    <ul className="suggestions">
      {EXAMPLES.map((e) => (
        <li key={e.key}>
          <button type="button" className="suggestion" onClick={() => onPick(e.example)}>
            <span className="suggestion-type">{e.type}</span>
            <span className="suggestion-text">{e.example}</span>
          </button>
        </li>
      ))}
    </ul>
  )
}
