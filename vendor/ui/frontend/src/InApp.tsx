import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, type EngineResponse, type Site } from './api'
import type { PanelTab } from './components/Answer'
import { ExamplesDialog, SitesDialog } from './components/Dialogs'
import { ConnectionNotice } from './components/ConnectionNotice'
import { EvidencePanel } from './components/EvidencePanel'
import { IconClose } from './components/Icons'
import { ChatList } from './components/inapp/ChatList'
import { ExampleChips, InAppComposer } from './components/inapp/Composer'
import { Thread } from './components/inapp/Thread'
import { TopBar } from './components/inapp/TopBar'
import iconBack from './components/inapp/icons/back.svg'
import './inapp.css'
import { useChat } from './useChat'

// 지도 자료가 커서 매뉴얼을 처음 열 때 불러온다.
const Manual = lazy(() => import('./components/manual/Manual'))
/** 이 폭부터 매뉴얼을 채팅 옆에 나란히 둔다 (inapp.css와 같은 값) */
const DOCKED = '(min-width: 1200px)'

/**
 * 인앱(메신저형) 모드 `?view=app`. 논문 Figure용 1:1 채팅 화면이다.
 * 대화 처리(useChat)·근거 패널·대화 상자는 기본 화면과 같고, 화면 배치와 말풍선만 다르다.
 * 디자인: Figma "03 인앱 시안 (Figure)" — 넓으면 I01(대화 기록 + 채팅), 767px 이하는 M01~M03(채팅 하나).
 */
export default function InApp() {
  const { connection, chats, activeId, setActiveId, turns, busy, resumed, context, send, retry } = useChat()
  const { engine } = connection
  const [sites, setSites] = useState<Site[] | null>(null)
  const [sitesError, setSitesError] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  // 상세 근거·큰 그래프 시트 (넓으면 오른쪽, 좁으면 아래)
  const [sheet, setSheet] = useState<{ response: EngineResponse; tab: PanelTab } | null>(null)
  const [dialog, setDialog] = useState<'sites' | 'examples' | null>(null)
  const [showList, setShowList] = useState(false) // 좁은 화면: 대화 기록 목록을 볼 때
  const [manual, setManual] = useState(false) // 매뉴얼 (넓으면 오른쪽 패널, 좁으면 전체 화면)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (connection.offline) return
    api.sites().then(
      (r) => { setSites(r.sites); setSitesError(null) },
      () => setSitesError('지점 목록을 불러오지 못했습니다. 서버 연결을 확인해 주세요.'),
    )
  }, [connection.offline])

  // 상단 문서 아이콘: 이 대화에서 근거를 볼 수 있는 가장 최근 답
  const latest = useMemo(() => {
    for (let i = turns.length - 1; i >= 0; i--) {
      const t = turns[i]
      if (t.role === 'bot' && t.state === 'done' && t.response?.evidence_available) return t.response
    }
    return null
  }, [turns])

  // 맥락 줄 (엔진 bot.site, bot.asof 그대로). 없으면 지원 지점 범위를 보인다.
  const rivers = sites ? [...new Set(sites.map((s) => s.river).filter(Boolean))].join('·') : ''
  const status = resumed
    ? '봇 · 지난 대화'
    : context
      ? `봇 · ${context.site_name}${context.asof ? `, ${context.asof}` : ''} 기준`
      : sites
        ? `봇 · ${rivers} ${sites.length}개 지점`
        : '봇'

  useEffect(() => {
    if (!manual || sheet || dialog) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setManual(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [manual, sheet, dialog])

  function openManual() {
    setSheet(null)
    setManual(true)
  }

  function openSheet(response: EngineResponse, tab: PanelTab) {
    setManual(false)
    setSheet({ response, tab })
  }

  function submit() {
    if (send(draft)) setDraft('')
  }

  function newChat() {
    if (busy) return
    setActiveId(null)
    setSheet(null)
    setDraft('')
    setShowList(false)
    requestAnimationFrame(() => inputRef.current?.focus())
  }

  function openChat(id: string) {
    if (busy) return
    setActiveId(id)
    setSheet(null)
    setShowList(false)
  }

  function fill(text: string) {
    setDraft(text)
    setDialog(null)
    setShowList(false)
    if (!window.matchMedia(DOCKED).matches) setManual(false) // 입력창을 가리는 폭에서는 닫는다
    requestAnimationFrame(() => {
      inputRef.current?.focus()
      inputRef.current?.setSelectionRange(text.length, text.length)
    })
  }

  const fillSite = (name: string) => fill(draft.trim() ? `${draft.trim()} ${name}` : `${name}의 `)

  const closeSheet = useCallback(() => setSheet(null), [])
  const switchTab = useCallback((tab: PanelTab) => setSheet((cur) => (cur ? { ...cur, tab } : cur)), [])
  const closeDialog = useCallback(() => setDialog(null), [])

  return (
    <div className={`inapp ${showList ? 'is-list' : ''} ${manual ? 'has-manual' : ''}`}>
      <ChatList
        chats={chats}
        activeId={activeId}
        sites={sites}
        busy={busy}
        mock={engine === 'mock'}
        onNew={newChat}
        onOpen={openChat}
        onManual={openManual}
        onSites={() => setDialog('sites')}
        onExamples={() => setDialog('examples')}
      />

      <main className="inapp-chat">
        <TopBar
          status={status}
          statusSuffix={context && !resumed ? '으로 이어서 답해요' : undefined}
          mock={engine === 'mock'}
          busy={busy}
          onBack={() => setShowList(true)}
          onEvidence={latest ? () => openSheet(latest, 'evidence') : null}
          onNew={newChat}
          onManual={openManual}
          onSites={() => setDialog('sites')}
          onExamples={() => setDialog('examples')}
        />
        <ConnectionNotice connection={connection} />
        <Thread
          turns={turns}
          busy={busy}
          resumed={resumed}
          onRetry={retry}
          onManual={openManual}
          onPanel={openSheet}
        />
        <div className="inapp-dock">
          {turns.length === 0 && <ExampleChips onPick={fill} />}
          <InAppComposer value={draft} onChange={setDraft} onSend={submit} busy={busy} inputRef={inputRef} />
        </div>
      </main>

      {manual && (
        <>
          <div className="inapp-manual-scrim" onClick={() => setManual(false)} aria-hidden />
          <aside className="inapp-manual" aria-label="매뉴얼">
            <header className="inapp-manual-head">
              <button type="button" className="inapp-pill inapp-round inapp-only-mob" onClick={() => setManual(false)} aria-label="대화로 돌아가기">
                <img src={iconBack} alt="" />
              </button>
              <h2>매뉴얼</h2>
              <button type="button" className="icon-btn inapp-only-desk" onClick={() => setManual(false)} aria-label="매뉴얼 닫기">
                <IconClose />
              </button>
            </header>
            <Suspense fallback={<p className="manual-loading muted">매뉴얼을 불러오는 중…</p>}>
              <Manual onExample={fill} onSite={fillSite} />
            </Suspense>
          </aside>
        </>
      )}

      <EvidencePanel response={sheet?.response ?? null} tab={sheet?.tab ?? 'evidence'} onTab={switchTab} onClose={closeSheet} />

      {dialog === 'sites' && (
        <SitesDialog
          sites={sites}
          error={sitesError}
          onClose={closeDialog}
          onPick={fillSite}
        />
      )}
      {dialog === 'examples' && <ExamplesDialog onPick={fill} onClose={closeDialog} />}
    </div>
  )
}
