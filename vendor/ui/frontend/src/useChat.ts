import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, sleep, waitForJob } from './api'
import { loadChats, newChat as makeChat, saveChats, uid, type BotTurn, type Chat } from './chat'

import { useConnection } from './useConnection'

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
  const [live, setLive] = useState<ReadonlyMap<string, string>>(() => new Map())

  const requests = useRef(new Map<string, { sessionId: string; clientId: string; jobId?: string }>())
  const onRestart = useCallback(() => {
    sessions.current.clear()
    requests.current.clear()
    setLive(new Map())
  }, [])
  const connection = useConnection(onRestart)

  const active = chats.find((c) => c.id === activeId) ?? null
  const turns = useMemo(() => active?.turns ?? [], [active])
  const busy = chats.some((c) => c.turns.some((t) => t.role === 'bot' && t.state === 'pending'))
  const resumed = active !== null && turns.some((t) => t.role === 'bot' && t.state === 'done') && !live.has(active.id)
  // 맥락 줄: 엔진 세션이 살아 있을 때 가장 최근 답변이 남긴 지점·기준일 (엔진 bot.site, bot.asof)
  const context = useMemo(() => {
    for (let i = turns.length - 1; i >= 0; i--) {
      const t = turns[i]
      if (t.role === 'bot' && t.state === 'done') {
        return t.response && active && t.response.session_id === live.get(active.id) ? t.response.context ?? null : null
      }
    }
    return null
  }, [active, live, turns])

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
    setLive((cur) => new Map(cur).set(chatId, s.session_id))
    return s.session_id
  }

  async function run(chatId: string, botId: string, text: string) {
    try {
      const sid = await sessionFor(chatId)
      let request = requests.current.get(botId)
      if (!request || request.sessionId !== sid) {
        request = { sessionId: sid, clientId: uid() }
        requests.current.set(botId, request)
      }
      // 응답 유실 시 같은 질문을 한 번만 실행한다. 작업 번호가 있으면 조회만 재개한다.
      for (let attempt = 0; attempt < 3 && !request.jobId; attempt++) {
        try {
          request.jobId = (await api.postMessage(sid, text, request.clientId)).job_id
        } catch (e) {
          if (e instanceof ApiError || attempt === 2) throw e
          await sleep(800)
        }
      }
      let previous = ''
      const job = await waitForJob(request.jobId!, (job) => {
        const snapshot = JSON.stringify([job.progress, job.started_at, job.stage_started_at, job.expected_seconds, job.model_cold_at_start])
        if (snapshot !== previous) {
          previous = snapshot
          patchTurn(chatId, botId, {
            progress: job.progress, jobId: job.job_id, startedAt: job.started_at, stageStartedAt: job.stage_started_at,
            expectedSeconds: job.expected_seconds, modelColdAtStart: job.model_cold_at_start,
          })
        }
      })
      requests.current.delete(botId)
      if (job.job_status === 'completed' && job.response) {
        patchTurn(chatId, botId, { state: 'done', response: job.response })
      } else {
        patchTurn(chatId, botId, { state: 'failed', jobId: job.job_id, error: job.error?.message ?? '요청을 처리하지 못했습니다.' })
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        // 서버가 다시 시작되어 엔진 대화 상태가 사라진 경우
        sessions.current.delete(chatId)
        requests.current.delete(botId)
        setLive((cur) => {
          const next = new Map(cur)
          next.delete(chatId)
          return next
        })
        patchTurn(chatId, botId, {
          state: 'failed',
          error: '이전 대화나 작업을 찾을 수 없습니다. 다시 시도하면 새 대화로 시작합니다. 앞 대화의 지점·날짜를 다시 입력해 주세요.',
        })
      } else if (e instanceof ApiError) {
        patchTurn(chatId, botId, { state: 'failed', error: `서버가 요청을 처리하지 못했습니다 (HTTP ${e.status}). 잠시 뒤 다시 시도해 주세요.` })
      } else {
        connection.connectionLost()
        patchTurn(chatId, botId, { state: 'failed', error: '서버에 연결할 수 없습니다. 연결을 확인한 뒤 다시 시도해 주세요.' })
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
      { id: botId, role: 'bot' as const, question: q, state: 'pending' as const, submittedAt: Date.now() },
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
    const previous = active.turns.find(t => t.id === botId)
    if (previous?.role === 'bot' && previous.state === 'done') {
      send(question)
      return
    }
    patchTurn(active.id, botId, {
      state: 'pending', error: undefined, progress: null, expectedSeconds: null, modelColdAtStart: null,
      submittedAt: requests.current.has(botId) && previous?.role === 'bot' ? previous.submittedAt : Date.now(),
    })
    void run(active.id, botId, question)
  }

  return { connection, chats, active, activeId, setActiveId, turns, busy, live, resumed, context, send, retry }
}
