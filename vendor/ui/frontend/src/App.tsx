import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { api, type EngineResponse, type Site } from './api'
import { Answer, Failed, Pending, type PanelTab } from './components/Answer'
import { Composer } from './components/Composer'
import { ExamplesDialog, SitesDialog, Suggestions } from './components/Dialogs'
import { ConnectionNotice } from './components/ConnectionNotice'
import { EvidencePanel } from './components/EvidencePanel'
import { IconBook, IconChevron, IconEdit, IconMenu, IconPanel, Logo } from './components/Icons'
import { Sidebar } from './components/Sidebar'
import { useChat } from './useChat'

// 지도 자료가 커서 매뉴얼을 처음 열 때 불러온다.
const Manual = lazy(() => import('./components/manual/Manual'))

export default function App() {
  const { connection, chats, active, activeId, setActiveId, turns, busy, resumed, context, send: sendChat, retry } = useChat()
  const { engine } = connection
  const [sites, setSites] = useState<Site[] | null>(null)
  const [sitesError, setSitesError] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  // 오른쪽 패널(모바일은 아래 시트): 어느 답변의 그래프 또는 상세 근거를 보는지
  const [panel, setPanel] = useState<{ response: EngineResponse; tab: PanelTab } | null>(null)
  const [dialog, setDialog] = useState<'sites' | 'examples' | null>(null)
  const [collapsed, setCollapsed] = useState(false) // 데스크톱 사이드바 접기
  const [drawer, setDrawer] = useState(false) // 모바일 메뉴
  const [manual, setManual] = useState(false) // 본문 자리에 매뉴얼을 보일 때
  const listRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (connection.offline) return
    api.sites().then(
      (r) => { setSites(r.sites); setSitesError(null) },
      () => setSitesError('지점 목록을 불러오지 못했습니다. 서버 연결을 확인해 주세요.'),
    )
  }, [connection.offline])

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' })
  }, [turns, manual])

  function send(text: string) {
    if (sendChat(text)) setDraft('')
  }

  function newChat() {
    if (busy) return
    setActiveId(null)
    setPanel(null)
    setDraft('')
    setDrawer(false)
    setManual(false)
    requestAnimationFrame(() => inputRef.current?.focus())
  }

  function openManual() {
    setManual(true)
    setPanel(null)
    setDrawer(false)
  }

  function openChat(id: string) {
    // 매뉴얼을 보다가 하던 대화로 돌아갈 때는 답변을 만드는 중이어도 된다.
    if (manual && id === activeId) {
      setManual(false)
      setDrawer(false)
      return
    }
    if (busy) return
    setManual(false)
    setActiveId(id)
    setPanel(null)
    setDrawer(false)
  }

  function fill(text: string) {
    setDraft(text)
    setDialog(null)
    setDrawer(false)
    setManual(false)
    requestAnimationFrame(() => {
      inputRef.current?.focus()
      inputRef.current?.setSelectionRange(text.length, text.length)
    })
  }

  const fillSite = (name: string) => fill(draft.trim() ? `${draft.trim()} ${name}` : `${name}의 `)

  const closePanel = useCallback(() => setPanel(null), [])
  const switchTab = useCallback((tab: PanelTab) => setPanel((cur) => (cur ? { ...cur, tab } : cur)), [])
  // 같은 답변의 같은 탭을 다시 누르면 닫는다.
  const togglePanel = (response: EngineResponse, tab: PanelTab) =>
    setPanel((cur) => (cur?.response.response_id === response.response_id && cur.tab === tab ? null : { response, tab }))
  const closeDialog = useCallback(() => setDialog(null), [])
  const mock = engine === 'mock'
  const home = turns.length === 0

  return (
    <div className={`app ${collapsed ? 'is-collapsed' : ''} ${drawer ? 'is-drawer' : ''} ${panel ? 'has-panel' : ''}`}>
      <Sidebar
        chats={chats}
        activeId={activeId}
        mock={mock}
        busy={busy}
        manual={manual}
        onNew={newChat}
        onManual={openManual}
        onSites={() => {
          setDialog('sites')
          setDrawer(false)
        }}
        onExamples={() => {
          setDialog('examples')
          setDrawer(false)
        }}
        onOpen={openChat}
        onCollapse={() => (window.matchMedia('(max-width: 767px)').matches ? setDrawer(false) : setCollapsed(true))}
      />
      <div className="drawer-scrim" onClick={() => setDrawer(false)} aria-hidden />

      <main className="main">
        <header className="topbar">
          {manual ? (
            <button type="button" className="icon-btn only-mobile topbar-back" onClick={() => setManual(false)} aria-label="대화로 돌아가기">
              <IconChevron />
            </button>
          ) : (
            <button type="button" className="icon-btn only-mobile" onClick={() => setDrawer(true)} aria-label="메뉴 열기">
              <IconMenu />
            </button>
          )}
          {collapsed && (
            <button type="button" className="icon-btn only-desktop" onClick={() => setCollapsed(false)} aria-label="메뉴 열기">
              <IconPanel />
            </button>
          )}
          {!manual && <Logo size={30} className="topbar-logo" alt={active ? 'ALGent' : ''} />}
          <h1 className="topbar-title">
            {manual ? '매뉴얼' : active?.title ?? (
              <>
                <span className="topbar-brand">ALGent</span>
                <span className="topbar-new-title">새 대화</span>
              </>
            )}
          </h1>
          {mock && (
            <span className="badge-mock" title="실제 엔진이 아닌 개발용 가짜 응답입니다">
              개발용 mock
            </span>
          )}
          {!manual && (
            <button type="button" className="icon-btn only-mobile" onClick={newChat} disabled={busy} aria-label="새 대화">
              <IconEdit />
            </button>
          )}
        </header>

        <ConnectionNotice connection={connection} />
        {manual ? (
          <Suspense fallback={<p className="manual-loading muted">매뉴얼을 불러오는 중…</p>}>
            <Manual onExample={fill} onSite={fillSite} />
          </Suspense>
        ) : home ? (
          <div className="home">
            <Logo size={84} className="home-logo" />
            <h2>어느 지점의 녹조가 궁금하세요?</h2>
            <p className="home-sub">등록 관측 자료, 지점별 TFT 예측, 조류경보제 운영 매뉴얼을 근거로 답합니다.</p>
            <Composer
              value={draft}
              onChange={setDraft}
              onSend={() => send(draft)}
              busy={busy}
              inputRef={inputRef}
              placeholder="지점과 날짜를 함께 적어 주세요. 예: 칠서 2023-06-12 기준 7일 후 예측값"
            />
            <Suggestions onPick={fill} />
            <button type="button" className="home-manual" onClick={openManual}>
              <IconBook size={18} />
              매뉴얼 보기
            </button>
          </div>
        ) : (
          <>
            <div className="thread" ref={listRef}>
              <div className="column">
                {turns.map((t) =>
                  t.role === 'user' ? (
                    <div key={t.id} className="user-row">
                      <p className="user-msg">{t.text}</p>
                    </div>
                  ) : t.state === 'pending' ? (
                    <Pending key={t.id} turn={t} />
                  ) : t.state === 'failed' ? (
                    <Failed key={t.id} error={t.error} jobId={t.jobId} onRetry={() => retry(t.id, t.question)} disabled={busy} />
                  ) : t.response ? (
                    <Answer
                      key={t.id}
                      response={t.response}
                      onRetry={() => retry(t.id, t.question)}
                      busy={busy}
                      openTab={panel?.response.response_id === t.response.response_id ? panel.tab : null}
                      onPanel={togglePanel}
                    />
                  ) : null,
                )}
              </div>
            </div>
            <div className="dock">
              {resumed ? (
                <p className="context-line">
                  지난 대화예요. 이어서 질문하면 새로 시작하므로 앞 대화의 지점·날짜는 이어지지 않아요.
                </p>
              ) : (
                context && (
                  <p className="context-line">
                    <span className="context-label">이어서 질문</span>
                    <span className="context-value">
                      {[context.site_name, context.asof && `${context.asof} 기준`].filter(Boolean).join(' · ')}
                    </span>
                  </p>
                )
              )}
              <Composer
                value={draft}
                onChange={setDraft}
                onSend={() => send(draft)}
                busy={busy}
                inputRef={inputRef}
                placeholder="질문을 입력하세요."
              />
              <p className="dock-note">예측값은 연구용이며 공식 조류경보 발령 판단이 아닙니다.</p>
            </div>
          </>
        )}
      </main>

      <EvidencePanel response={panel?.response ?? null} tab={panel?.tab ?? 'evidence'} onTab={switchTab} onClose={closePanel} />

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
