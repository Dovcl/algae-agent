import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, type Warmup } from './api'

/** 상태 조회는 배포본의 유휴 시간을 연장하지 않는다. 다시 연결해도 질문은 보내지 않는다. */
export function useConnection(onRestart: () => void) {
  const [offline, setOffline] = useState(false)
  const [engine, setEngine] = useState<string | null>(null)
  const [warmup, setWarmup] = useState<Warmup | null>(null)
  const [checking, setChecking] = useState(false)
  const active = useRef(false)
  const probing = useRef(false)
  const id = useRef<string | undefined>(undefined)
  const deployment = useRef<boolean | null>(null)

  const reconnect = useCallback(async () => {
    if (probing.current) return
    probing.current = true
    setChecking(true)
    try {
      const health = await api.health()
      if (!active.current) return
      if (id.current && health.instance_id && id.current !== health.instance_id) onRestart()
      id.current = health.instance_id
      setOffline(false)
      setEngine(health.engine)
      if (deployment.current !== false) {
        try {
          const state = await api.warmup()
          if (!active.current) return
          deployment.current = !!state.status
          setWarmup(state.status ? state : null)
        } catch (e) {
          if ((e instanceof ApiError && e.status === 404) || e instanceof SyntaxError) {
            deployment.current = false // 연구실 원본 서버에는 배포 전용 경로가 없다.
          }
        }
      }
    } catch {
      if (active.current) setOffline(true)
    } finally {
      probing.current = false
      if (active.current) setChecking(false)
    }
  }, [onRestart])

  const loadingModel = warmup?.status === 'loading'
  useEffect(() => {
    active.current = true
    const initial = window.setTimeout(reconnect, 0)
    const tick = window.setInterval(() => {
      if (!document.hidden) void reconnect()
    }, loadingModel ? 2000 : 15000)
    function visible() {
      if (!document.hidden) void reconnect()
    }
    document.addEventListener('visibilitychange', visible)
    return () => {
      active.current = false
      clearTimeout(initial)
      clearInterval(tick)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [reconnect, loadingModel])

  const connectionLost = useCallback(() => {
    setOffline(true)
    void reconnect()
  }, [reconnect])

  return { offline, engine, checking, reconnect, connectionLost, warmup }
}
