import type { useConnection } from '../useConnection'

function startHint() {
  if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) return '관리자에게 서버 실행 상태를 확인해 주세요.'
  const ua = navigator.userAgent
  if (/Windows/i.test(ua)) return '바탕화면의 ALGENT 또는 배포 폴더의 START.bat를 실행해 주세요.'
  if (/Macintosh/i.test(ua)) return '배포 폴더의 ALGENT.app 또는 START.command를 실행해 주세요.'
  return '배포 폴더에서 bash start.sh를 실행해 주세요.'
}

export function ConnectionNotice({ connection }: { connection: ReturnType<typeof useConnection> }) {
  const { offline, warmup, checking, reconnect } = connection
  if (offline) return (
    <div className="connection-notice" role="status">
      <span>ALGENT와 연결이 끊겼습니다. 한동안 사용하지 않았다면 자동 종료되었을 수 있습니다. {startHint()}</span>
      <button type="button" className="action" disabled={checking} onClick={() => void reconnect()}>
        {checking ? '연결 확인 중…' : '다시 연결'}
      </button>
    </div>
  )
  if (!warmup) return null
  const processor = { gpu: 'GPU', cpu: 'CPU', mixed: 'CPU + GPU' }[warmup.processor ?? 'cpu']
  return (
    <div className="connection-notice" role="status">
      {warmup.status === 'loading' && <span>답변 모델을 불러오고 있습니다. 보내신 질문은 준비 후 처리합니다.</span>}
      {warmup.status === 'failed' && <span>{warmup.detail || '모델을 미리 불러오지 못했습니다. 질문을 보내면 다시 시도합니다.'}</span>}
      {warmup.status === 'disabled' && <span>{warmup.detail || '모델 미리 로딩이 꺼져 있습니다.'}</span>}
      {warmup.processor && <span>최근 확인한 추론 장치 · {processor}{warmup.device && ` (${warmup.device})`}</span>}
      <a href="/api/deployment/help" target="_blank" rel="noreferrer">설치·업데이트·삭제 안내</a>
    </div>
  )
}
