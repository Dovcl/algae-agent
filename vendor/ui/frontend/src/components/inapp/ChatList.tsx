import { useMemo, useState } from 'react'
import type { Site } from '../../api'
import type { Chat } from '../../chat'
import { BotAvatar } from './BotAvatar'
import { kindOf, listTime, preview, siteLabel } from './format'
import iconEdit from './icons/edit.svg'
import iconSearch from './icons/search.svg'

interface Props {
  chats: Chat[]
  activeId: string | null
  sites: Site[] | null
  busy: boolean
  mock: boolean
  onNew: () => void
  onOpen: (id: string) => void
  onManual: () => void
  onSites: () => void
  onExamples: () => void
}

/** 왼쪽 대화 기록 (Figma I01 ChatList, InApp/ListItem). 모바일에서는 이 목록만 보이는 화면이 된다. */
export function ChatList({ chats, activeId, sites, busy, mock, onNew, onOpen, onManual, onSites, onExamples }: Props) {
  const [query, setQuery] = useState('')
  const rows = useMemo(() => {
    const term = query.trim()
    return chats
      .map((c) => ({ chat: c, text: preview(c) }))
      .filter(({ chat, text }) => !term || chat.title.includes(term) || text.includes(term))
  }, [chats, query])

  return (
    <aside className="inapp-list" aria-label="대화 기록">
      <header className="inapp-list-head">
        <div className="inapp-list-brand">
          <BotAvatar size={32} />
          <h1>ALGent 대화</h1>
        </div>
        <button type="button" className="inapp-icon-btn" onClick={onNew} disabled={busy} aria-label="새 대화">
          <img src={iconEdit} alt="" />
        </button>
      </header>

      <label className="inapp-search">
        <img src={iconSearch} alt="" />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="대화 검색" aria-label="대화 검색" />
      </label>

      <ul className="inapp-items">
        {rows.map(({ chat, text }) => {
          const selected = chat.id === activeId
          const label = siteLabel(chat, sites)
          return (
            <li key={chat.id}>
              <button
                type="button"
                className={`inapp-item ${selected ? 'is-selected' : ''}`}
                aria-current={selected ? 'page' : undefined}
                onClick={() => onOpen(chat.id)}
                disabled={busy}
              >
                <span className={`inapp-item-avatar is-${kindOf(chat)}`}>{label ?? <BotAvatar size={32} />}</span>
                <span className="inapp-item-text">
                  <span className="inapp-item-top">
                    <span className="inapp-item-title">{chat.title}</span>
                    <span className="inapp-item-time">{listTime(chat.updatedAt)}</span>
                  </span>
                  <span className="inapp-item-preview">{text}</span>
                </span>
              </button>
            </li>
          )
        })}
        {chats.length === 0 && <li className="inapp-list-empty">아직 대화가 없어요. 질문을 보내면 여기에 쌓여요.</li>}
        {chats.length > 0 && rows.length === 0 && <li className="inapp-list-empty">찾는 대화가 없어요.</li>}
      </ul>

      <footer className="inapp-list-foot">
        <button type="button" className="inapp-link" onClick={onManual}>
          매뉴얼
        </button>
        <button type="button" className="inapp-link" onClick={onSites}>
          {sites ? `지원 지점 ${sites.length}곳` : '지원 지점'}
        </button>
        <button type="button" className="inapp-link" onClick={onExamples}>
          질문 예시
        </button>
        {mock && (
          <span className="inapp-mock" title="실제 엔진이 아닌 개발용 가짜 응답입니다">
            개발용 mock
          </span>
        )}
      </footer>
    </aside>
  )
}
