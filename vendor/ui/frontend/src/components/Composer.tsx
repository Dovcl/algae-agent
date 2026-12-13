import { useEffect, type RefObject } from 'react'
import { IconArrowUp } from './Icons'

interface Props {
  value: string
  onChange: (v: string) => void
  onSend: () => void
  busy: boolean
  placeholder: string
  inputRef: RefObject<HTMLTextAreaElement | null>
}

export function Composer({ value, onChange, onSend, busy, placeholder, inputRef }: Props) {
  // 입력창 높이를 내용에 맞춘다 (최대 높이는 CSS).
  useEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [value, inputRef])

  const canSend = !busy && value.trim().length > 0

  return (
    <form
      className={`composer ${busy ? 'is-busy' : ''}`}
      onSubmit={(e) => {
        e.preventDefault()
        if (canSend) onSend()
      }}
    >
      <textarea
        ref={inputRef}
        value={value}
        rows={1}
        placeholder={busy ? '답변을 만드는 중이에요. 끝나면 이어서 입력할 수 있어요.' : placeholder}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            if (canSend) onSend()
          }
        }}
        aria-label="질문 입력"
      />
      {busy ? (
        // 엔진에 취소 기능이 없어 멈춤 버튼처럼 보이지 않게 진행 표시만 둔다.
        <span className="send is-busy" role="status" aria-label="답변을 만드는 중" title="엔진에는 취소 기능이 없어 끝날 때까지 기다립니다">
          <span className="send-spinner" aria-hidden />
        </span>
      ) : (
        <button type="submit" className="send" disabled={!canSend} aria-label="보내기">
          <IconArrowUp size={18} />
        </button>
      )}
    </form>
  )
}
