import { useEffect, useRef, useState } from 'react'
import { BotAvatar } from './BotAvatar'
import iconBack from './icons/back.svg'
import iconDoc from './icons/doc.svg'
import iconMoreInk from './icons/more-ink.svg'
import iconMore from './icons/more.svg'

interface Props {
  /** 맥락 줄. 넓은 화면에서만 suffix를 붙인다 ("…기준" + "으로 이어서 답해요"). */
  status: string
  statusSuffix?: string
  mock: boolean
  busy: boolean
  onBack: () => void
  /** 이 대화에서 근거를 볼 답이 없으면 null */
  onEvidence: (() => void) | null
  onNew: () => void
  onManual: () => void
  onSites: () => void
  onExamples: () => void
}

/** Figma I01·M01 TopBar: 반투명 흰 알약 두 개(봇 이름·맥락 줄 / 상세 근거·더보기). 좁은 화면은 왼쪽에 < 버튼. */
export function TopBar({ status, statusSuffix, mock, busy, onBack, onEvidence, onNew, onManual, onSites, onExamples }: Props) {
  const [menu, setMenu] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menu) return
    const onDown = (e: MouseEvent) => !menuRef.current?.contains(e.target as Node) && setMenu(false)
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenu(false)
    document.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey)
    }
  }, [menu])

  const pick = (fn: () => void) => () => {
    setMenu(false)
    fn()
  }

  return (
    <header className="inapp-top">
      <button type="button" className="inapp-pill inapp-round inapp-only-mob" onClick={onBack} aria-label="대화 목록">
        <img src={iconBack} alt="" />
      </button>
      <div className="inapp-pill inapp-peer">
        <BotAvatar size={40} />
        <div className="inapp-peer-name">
          <strong>ALGent</strong>
          <span>
            {status}
            {statusSuffix && <span className="inapp-only-desk">{statusSuffix}</span>}
          </span>
        </div>
      </div>
      <div className="inapp-pill inapp-actions" ref={menuRef}>
        <button
          type="button"
          className="inapp-icon-btn is-48 inapp-only-desk"
          onClick={onEvidence ?? undefined}
          disabled={!onEvidence}
          aria-label="상세 근거"
          title={onEvidence ? '상세 근거' : '근거를 볼 답변이 아직 없어요'}
        >
          <img src={iconDoc} alt="" />
        </button>
        <button
          type="button"
          className="inapp-icon-btn is-48"
          onClick={() => setMenu((v) => !v)}
          aria-label="더보기"
          aria-expanded={menu}
          aria-haspopup="menu"
        >
          <img src={iconMore} alt="" className="inapp-only-desk" />
          <img src={iconMoreInk} alt="" className="inapp-only-mob" />
        </button>
        {menu && (
          <div className="inapp-menu" role="menu">
            <button type="button" role="menuitem" onClick={pick(onNew)} disabled={busy}>
              새 대화
            </button>
            <button type="button" role="menuitem" onClick={pick(onManual)}>
              매뉴얼
            </button>
            <button type="button" role="menuitem" onClick={onEvidence ? pick(onEvidence) : undefined} disabled={!onEvidence}>
              상세 근거
            </button>
            <button type="button" role="menuitem" onClick={pick(onSites)}>
              지원 지점
            </button>
            <button type="button" role="menuitem" onClick={pick(onExamples)}>
              질문 예시
            </button>
            <a role="menuitem" href={location.pathname}>
              기본 화면으로
            </a>
            {mock && <p className="inapp-menu-note">엔진 · 개발용 mock (수치는 실제 값이 아닙니다)</p>}
          </div>
        )}
      </div>
    </header>
  )
}
