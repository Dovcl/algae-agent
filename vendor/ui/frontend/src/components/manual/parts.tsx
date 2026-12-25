import type { ReactNode } from 'react'

/** 채운 점 = 예측 가능, 빈 점 = 조회만 (Figma Manual/Marker) */
export function Marker({ filled }: { filled: boolean }) {
  return <span className={`manual-marker ${filled ? 'is-filled' : ''}`} aria-hidden />
}

export function Segment<T extends string>({
  label,
  value,
  options,
  onChange,
  className = '',
}: {
  label: string
  value: T
  options: { value: T; label: ReactNode }[]
  onChange: (v: T) => void
  className?: string
}) {
  return (
    <div className={`manual-seg ${className}`} role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={o.value === value ? 'is-active' : ''}
          aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** 왼쪽 제목, 오른쪽 내용. 좁으면 위아래로 놓인다. */
export function Row({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="manual-row">
      <h3>{title}</h3>
      <div className="manual-row-body">{children}</div>
    </section>
  )
}

export function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="manual-bullets">
      {items.map((t) => (
        <li key={t}>{t}</li>
      ))}
    </ul>
  )
}

export function OutLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a className="manual-link" href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  )
}

export interface FlowStep {
  date: string
  role: string
  note: string
}

/** 날짜 흐름: 첫째 입력(회색) → 기준일(채움) → 예측하는 날(테두리) */
export function DateFlow({ steps }: { steps: [FlowStep, FlowStep, FlowStep] }) {
  return (
    <ol className="manual-flow">
      {steps.map((s, i) => (
        <li key={s.date}>
          <span className={`manual-flow-dot is-${i}`} aria-hidden />
          <strong>{s.date}</strong>
          <span className="manual-flow-role">{s.role}</span>
          <span className="manual-flow-note">{s.note}</span>
        </li>
      ))}
    </ol>
  )
}

export function StackBar({ items }: { items: { label: string; count: number; tone: string }[] }) {
  return (
    <div>
      <div className="manual-bar" aria-hidden>
        {items.map((i) => (
          <span key={i.label} className={`is-${i.tone}`} style={{ flexGrow: i.count }} />
        ))}
      </div>
      <ul className="manual-bar-legend">
        {items.map((i) => (
          <li key={i.label}>
            <span className={`is-${i.tone}`} aria-hidden />
            {i.label} {i.count}곳
          </li>
        ))}
      </ul>
    </div>
  )
}
