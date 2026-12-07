import { useEffect, type RefObject } from 'react'
import { EXAMPLES } from '../../examples'
import iconSend from './icons/send.svg'

interface Props {
  value: string
  onChange: (v: string) => void
  onSend: () => void
  busy: boolean
  inputRef: RefObject<HTMLTextAreaElement | null>
}

/** Figma InApp/Composer: 둥근 흰 입력칸 + 잉크색 원형 보내기(48px). 첨부·음성 같은 앱에 없는 기능은 없다. */
export function InAppComposer({ value, onChange, onSend, busy, inputRef }: Props) {
  // 입력칸 높이를 내용에 맞춘다 (최대 높이는 CSS). 'auto'로 재면 Firefox는 rows=1에도 두 줄 높이를 주므로 0에서 잰다.
  useEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = '0px'
    el.style.height = `${el.scrollHeight}px`
  }, [value, inputRef])

  const canSend = !busy && value.trim().length > 0

  return (
    <form
      className="inapp-composer"
      onSubmit={(e) => {
        e.preventDefault()
        if (canSend) onSend()
      }}
    >
      <div className="inapp-field">
        <textarea
          ref={inputRef}
          value={value}
          rows={1}
          placeholder={busy ? '답변을 만드는 중이에요…' : '질문을 입력하세요'}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              if (canSend) onSend()
            }
          }}
          aria-label="질문 입력"
        />
      </div>
      <button type="submit" className="inapp-send" disabled={!canSend} aria-label="보내기" aria-busy={busy}>
        <img src={iconSend} alt="" />
      </button>
    </form>
  )
}

/** 첫 화면에서 입력창 위에 두는 예시 질문 칩 (examples.ts) */
export function ExampleChips({ onPick }: { onPick: (text: string) => void }) {
  return (
    <div className="inapp-chips" role="list" aria-label="질문 예시">
      {EXAMPLES.map((e) => (
        <button key={e.key} type="button" role="listitem" className="inapp-chip" onClick={() => onPick(e.example)} title={e.example}>
          <span className="inapp-chip-type">{e.type}</span>
          <span className="inapp-chip-text">{e.example}</span>
        </button>
      ))}
    </div>
  )
}
