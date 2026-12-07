import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, sleep, waitForJob } from './api'
import { loadChats, newChat as makeChat, saveChats, uid, type BotTurn, type Chat } from './chat'

/**
 * 기본 화면(App)과 인앱 모드(InApp)가 같이 쓰는 대화 처리.
 * 엔진 세션·작업 확인·대화 저장만 맡고, 패널·입력칸 같은 화면 상태는 각 화면이 가진다.
 */
export function useChat() {
  const [chats, setChats] = useState<Chat[]>(loadChats)
  const [activeId, setActiveId] = useState<string | null>(null)
  // 화면 대화 id → 엔진 세션 id. 서버 메모리에만 있으므로 새로고침하면 비어 있다.
  const sessions = useRef(new Map<string, string>())
  // 지금 이 탭에서 엔진 세션이 살아 있는 대화 (화면 표시용)
  const [live, setLive] = useState<ReadonlySet<string>>(() => new Set())

  const active = chats.find((c) => c.id === activeId) ?? null
  const turns = useMemo(() => active?.turns ?? [], [active])
  const busy = chats.some((c) => c.turns.some((t) => t.role === 'bot' && t.state === 'pending'))
  const resumed = active !== null && turns.length > 0 && !live.has(active.id)
  // 맥락 줄: 엔진 세션이 살아 있을 때 가장 최근 답변이 남긴 지점·기준일 (엔진 bot.site, bot.asof)
  const context = useMemo(() => {
    for (let i = turns.length - 1; i >= 0; i--) {
      const t = turns[i]
      if (t.role === 'bot' && t.state === 'done') return t.response?.context ?? null
    }
    return null
  }, [turns])

  useEffect(() => saveChats(chats), [chats])

  const patchTurn = useCallback((chatId: string, botId: string, p: Partial<BotTurn>) => {
    setChats((cs) =>
      cs.map((c) =>
        c.id !== chatId
          ? c
          : {
              ...c,
              updatedAt: Date.now(),
              turns: c.turns.map((t) => (t.id === botId && t.role === 'bot' ? { ...t, ...p } : t)),
            },
      ),
    )
  }, [])

  async function sessionFor(chatId: string) {
    const known = sessions.current.get(chatId)
    if (known) return known
    const s = await api.createSession()
    sessions.current.set(chatId, s.session_id)
    setLive((cur) => new Set(cur).add(chatId))
    return s.session_id
  }

  async function run(chatId: string, botId: string, text: string) {
    let sid: string
    try {
      sid = await sessionFor(chatId)
    } catch {
      patchTurn(chatId, botId, { state: 'failed', error: '대화를 시작하지 못했습니다. 백엔드가 켜져 있는지 확인해 주세요.' })
      return
    }
    const clientId = uid()
    try {
      let jobId: string | null = null
      // 네트워크 오류로 응답을 못 받았을 때만 같은 client_message_id로 다시 보낸다 (서버가 중복 실행을 막음).
      for (let attempt = 0; attempt < 3 && !jobId; attempt++) {
        try {
          jobId = (await api.postMessage(sid, text, clientId)).job_id
        } catch (e) {
          if (e instanceof ApiError || attempt === 2) throw e
          await sleep(800)
        }
      }
      const job = await waitForJob(jobId!, (progress) => patchTurn(chatId, botId, { progress }))
      if (job.job_status === 'completed' && job.response) {
        patchTurn(chatId, botId, { state: 'done', response: job.response })
      } else {
        patchTurn(chatId, botId, { state: 'failed', error: job.error?.message ?? '요청을 처리하지 못했습니다.' })
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        // 서버가 다시 시작되어 엔진 대화 상태가 사라진 경우
        sessions.current.delete(chatId)
        setLive((cur) => {
          const next = new Set(cur)
          next.delete(chatId)
          return next
        })
        patchTurn(chatId, botId, {
          state: 'failed',
          error: '서버가 다시 시작되어 대화가 끊겼습니다. 다시 시도하면 새로 시작하며, 앞 대화의 지점·날짜는 이어지지 않습니다.',
        })
      } else {
        patchTurn(chatId, botId, { state: 'failed', error: `서버와 통신하지 못했습니다. (${(e as Error).message})` })
      }
    }
  }

  /** 질문을 보낸다. 빈 글이거나 다른 답을 기다리는 중이면 보내지 않고 false. */
  function send(text: string) {
    const q = text.trim()
    if (!q || busy) return false
    const botId = uid()
    const newTurns = [
      { id: uid(), role: 'user' as const, text: q, at: Date.now() },
      { id: botId, role: 'bot' as const, question: q, state: 'pending' as const },
    ]
    let chatId = activeId
    if (!chatId || !active) {
      const chat = makeChat(q, newTurns)
      chatId = chat.id
      setChats((cs) => [chat, ...cs])
      setActiveId(chatId)
    } else {
      const id = chatId
      setChats((cs) => {
        const cur = cs.find((c) => c.id === id)!
        return [{ ...cur, updatedAt: Date.now(), turns: [...cur.turns, ...newTurns] }, ...cs.filter((c) => c.id !== id)]
      })
    }
    void run(chatId, botId, q)
    return true
  }

  function retry(botId: string, question: string) {
    if (busy || !active) return
    patchTurn(active.id, botId, { state: 'pending', error: undefined, progress: null })
    void run(active.id, botId, question)
  }

  return { chats, active, activeId, setActiveId, turns, busy, live, resumed, context, send, retry }
}
