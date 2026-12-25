import type { Chat } from '../chat'
import { IconBook, IconEdit, IconList, IconPanel, IconPin, Logo } from './Icons'

interface Props {
  chats: Chat[]
  activeId: string | null
  mock: boolean
  busy: boolean
  /** 매뉴얼을 보는 중인지 */
  manual: boolean
  onNew: () => void
  onManual: () => void
  onSites: () => void
  onExamples: () => void
  onOpen: (id: string) => void
  onCollapse: () => void
}

export function Sidebar({ chats, activeId, mock, busy, manual, onNew, onManual, onSites, onExamples, onOpen, onCollapse }: Props) {
  return (
    <nav className="sidebar" aria-label="메뉴">
      <div className="side-head">
        <Logo />
        <span className="side-brand">ALGent</span>
        <button type="button" className="icon-btn side-collapse" onClick={onCollapse} aria-label="메뉴 닫기">
          <IconPanel />
        </button>
      </div>

      <button type="button" className={`side-item ${activeId === null && !manual ? 'is-active' : ''}`} onClick={onNew} disabled={busy}>
        <IconEdit />
        새 대화
      </button>
      <button
        type="button"
        className={`side-item ${manual ? 'is-active' : ''}`}
        aria-current={manual ? 'page' : undefined}
        onClick={onManual}
      >
        <IconBook />
        매뉴얼
      </button>
      <button type="button" className="side-item" onClick={onSites}>
        <IconPin />
        지원 지점
      </button>
      <button type="button" className="side-item" onClick={onExamples}>
        <IconList />
        질문 예시
      </button>

      {chats.length > 0 && (
        <>
          <p className="side-section">대화 기록</p>
          <ul className="side-history">
            {chats.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  className={`side-item ${c.id === activeId && !manual ? 'is-active' : ''}`}
                  aria-current={c.id === activeId && !manual ? 'page' : undefined}
                  onClick={() => onOpen(c.id)}
                  disabled={busy && !(manual && c.id === activeId)}
                  title={c.title}
                >
                  <span className="side-ellipsis">{c.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {mock && (
        <div className="side-engine">
          <strong>엔진 · 개발용 mock</strong>
          <span>수치는 실제 관측·예측값이 아닙니다</span>
        </div>
      )}
    </nav>
  )
}
